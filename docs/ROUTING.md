# Routing the robot's traffic to the add-on

The add-on only sees the robot if the robot's cloud traffic reaches the Home Assistant host. This page explains what has to happen, how to do it on pfSense, and how to do it on other routers.

Placeholders used below:

| Placeholder | Meaning | Example |
|---|---|---|
| `ROBOT_IP` | the robot's LAN address (give it a DHCP reservation) | `192.0.2.67` |
| `HA_IP` | the Home Assistant host running the add-on | `192.0.2.10` |
| `LAN_NET` | your LAN subnet | `192.0.2.0/24` |
| `PROXY_PORT` | add-on option `proxy_port` (mitmproxy listener) | `8080` |

## What has to happen

1. **Router → HA host.** The robot's TCP 80/443 traffic to Internet addresses goes to `HA_IP` instead of the Internet. Only those ports, only from `ROBOT_IP`; everything else (DNS, NTP, LAN) is left alone.
2. **HA host → proxy.** On the HA host, an iptables `REDIRECT` hands that traffic to mitmproxy on `PROXY_PORT`. The add-on does this itself when `manage_iptables: true` and `robot_ip: ROBOT_IP` are set (it needs `NET_ADMIN`, which the add-on requests). The rule it installs is equivalent to:

   ```sh
   iptables -t nat -A PREROUTING -s ROBOT_IP ! -d LAN_NET -p tcp -m multiport --dports 80,443 \
     -j REDIRECT --to-ports PROXY_PORT
   ```

3. **Proxy → cloud.** The proxy opens its own connections to 360 from the HA host, using the host's normal default route. The robot's push channel (port 80) is pointed at `HA_IP` by the proxy itself, through the `/list/get` answer, so no extra rule is needed for it.

Replies go straight from the HA host to the robot on the LAN; they never pass through the router. That asymmetry is expected; see the state notes below.

Check from the HA host (Terminal & SSH add-on, or the add-on log):

- the add-on log shows `iptables redirect for ROBOT_IP -> :PROXY_PORT` and the proxy listening;
- after the robot reconnects (power-cycle it, or wait a few minutes), the log shows `/list/get` and the robot's push login, and the bridge's `/api/status` updates.

## pfSense

This is the setup the project was developed on.

1. **Aliases** (*Firewall → Aliases*):
   - Host alias `S8_ROBOT` = `ROBOT_IP`.
   - Port alias `S8_PROXY_PORTS` = `80 443`.
2. **Gateway** (*System → Routing → Gateways → Add*):
   - Interface `LAN`, gateway `HA_IP`, name e.g. `S8PROXY_HA`.
   - Monitor IP: `HA_IP` (default). With the add-on's optional fail-open (`docs/OPERATIONS.md`) the monitor target becomes the address the watchdog stops answering when the proxy is unhealthy.
3. **Firewall rule** (*Firewall → Rules → LAN*), placed **above** the LAN default-allow rule:
   - Action `Pass`, protocol `TCP`, source `S8_ROBOT`.
   - Destination: **invert match** + `LAN net`, port `S8_PROXY_PORTS`.
   - Advanced → **Gateway** `S8PROXY_HA`.
   - Advanced → **State type `Sloppy`**. The robot and the HA host are on the same LAN, so pfSense sees only the robot→Internet half of each connection; with the default state type it drops the connection after a few packets.
4. **Fail-open when the HA host is down** (*System → Advanced → Miscellaneous*): leave **"Skip rules when gateway is down"** *unchecked*. Then, when `S8PROXY_HA` is marked down, pfSense ignores the rule's gateway and the robot talks to 360 directly (the 360 app keeps working). Checking it would instead drop the rule entirely, which also falls back to the default route; either way the robot reaches the cloud.
5. Reset states after changing the rule (*Diagnostics → States → Reset*, or filter by `ROBOT_IP` and kill), otherwise existing connections keep their old path.

Rollback: set the rule's gateway back to `default` (or disable the rule) and reset the robot's states.

Moving from another proxy host: add the new gateway, switch the rule's gateway to it, reset states. Keep the old host's proxy stopped (not uninstalled) until the add-on has run for a while; switching back is one dropdown.

## Other routers

Any router that can do **source-based policy routing** works the same way: "TCP from `ROBOT_IP` to non-LAN destinations on ports 80/443 → next hop `HA_IP`".

| Router | Where |
|---|---|
| OPNsense | Same as pfSense: gateway + LAN rule with *Gateway* set, state type *sloppy*. |
| OpenWrt | `pbr` package: policy with source `ROBOT_IP`, dest port `80 443`, interface = a route via `HA_IP`; or `ip rule add from ROBOT_IP table 100` + `ip route add default via HA_IP table 100` plus a firewall mark for the ports. |
| MikroTik | `/ip firewall mangle` mark-routing for `src-address=ROBOT_IP protocol=tcp dst-port=80,443 dst-address=!LAN_NET`, then `/ip route add gateway=HA_IP routing-table=<mark>`. |
| UniFi | *Settings → Routing → Policy-Based Routes* (Traffic Routes): source device = robot, destination = Internet ports 80/443, next hop/interface `HA_IP` where supported. |
| Linux router | `iptables -t mangle ... -j MARK` + `ip rule fwmark` + a table with `default via HA_IP`. |

Watch for connection tracking on the router dropping the half-seen connections (pfSense/OPNsense "sloppy" state; on Linux-based routers `nf_conntrack_tcp_loose=1`, or exempt the robot's flows from `INVALID` drops).

### No policy routing: make the HA host the robot's gateway

If the router can't route by source, give the robot `HA_IP` as its default gateway with a **per-host DHCP option** (option 3, router) on its reservation. The robot then sends *all* its traffic to the HA host, so the HA host must also forward the rest:

- the add-on enables `net.ipv4.ip_forward` and adds `MASQUERADE` for `ROBOT_IP` when `manage_iptables` is on, so DNS/NTP/other traffic is forwarded out through the HA host;
- if the HA host or the add-on is down, the robot is offline (no fail-open), so prefer policy routing when you can.

### DNS override (not recommended with this add-on)

Upstream cn360-proxy can also be reached by resolving 360's API hostnames to `HA_IP` in your DNS server. The robot then connects to `HA_IP:80/443` directly, which the add-on's `! -d LAN_NET` redirect does not match, and the push servers are addressed by IP, not name. Use policy routing instead.

## Troubleshooting

| Symptom | Check |
|---|---|
| Add-on log shows no robot traffic | Router rule order/match (`ROBOT_IP`, ports, inverted LAN destination); reset the robot's states; `manage_iptables` + `robot_ip` set; HA host and robot on the same L2 segment. |
| Robot connects, then drops after a few packets | Router state tracking: use sloppy/loose state for the rule. |
| 360 app works but local control doesn't after a robot reboot | `S8_FORCE_PLAIN_PUSH` on (default); see the Reliability notes in `TODO.md`. |
| Robot offline when HA reboots | Expected for the DHCP-gateway method; with policy routing the gateway monitor should fail open within ~1 minute. |
| Another add-on already uses port 80 on the HA host | The robot's push port is `robot_port` (default 80); the add-on can't start while it's taken. Free the port or change `robot_port` (the proxy advertises it to the robot). |
