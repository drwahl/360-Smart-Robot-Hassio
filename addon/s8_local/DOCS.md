# 360 S8 Local

Local control of a 360 S8 robot vacuum from Home Assistant. The add-on runs two services
on the Home Assistant host:

- a patched [cn360-proxy](https://github.com/cavefire/cn360-proxy) (mitmproxy) that sits
  between the robot and 360's cloud, keeps the 360 app working and gives Home Assistant a
  local control channel to the robot;
- the **S8 bridge**, which decodes the robot's status and maps, keeps history, zones,
  rooms and schedules, and sends commands. The **360 S8 Local** integration talks to it.

All state (database, captured maps, push key, mitmproxy CA) lives in the add-on's `/data`
and is part of Home Assistant backups.

Project: <https://github.com/drwahl/360-Smart-Robot-Hassio>

## First-time setup

Do these in order; each step can be checked before the next.

1. **Install the add-on with commands off.** Keep `enable_commands` and
   `enable_unverified` off. Start it and check the log: the proxy listens on
   `proxy_port` and the bridge on `bridge_port`. Nothing reaches the robot yet.
2. **Set `robot_ip` and turn on `manage_iptables`.** Give the robot a DHCP reservation
   first. Restart the add-on; the log must show
   `iptables redirect for <ROBOT_IP> -> :<PROXY_PORT>`.
3. **Route the robot to this host at your router** (see *Routing* below). Then reset the
   router's connection states for the robot, or power-cycle the robot.
4. **Confirm in the log** that the robot arrives: `/list/get`, the robot's push login, and
   status updates. The 360 app should keep working.
5. **Add the integration**: *Settings → Devices & services → Add integration →
   360 S8 Local*, host `127.0.0.1` (or this host's address), token = `bridge_token` (any
   value if the token is empty and the bridge listens on loopback). The integration is
   installed via HACS (custom repository `https://github.com/drwahl/360-Smart-Robot-Hassio`,
   type *Integration*).
6. Only then, if you want control from Home Assistant, turn on `enable_commands`.

## Routing

Placeholders: `ROBOT_IP` (the robot), `HA_IP` (this Home Assistant host), `LAN_NET` (your
LAN subnet, e.g. `192.0.2.0/24`), `PROXY_PORT` (option `proxy_port`, default 8080).

### What has to happen

1. **Router → HA host.** The robot's TCP 80/443 traffic to Internet addresses goes to
   `HA_IP` instead of the Internet. Only those ports, only from `ROBOT_IP`; DNS, NTP and LAN
   traffic are left alone.
2. **HA host → proxy.** On the HA host an iptables `REDIRECT` hands that traffic to
   mitmproxy. With `manage_iptables: true` and `robot_ip` set the add-on installs it itself
   (and removes it when it stops):
   ```
   iptables -t nat -A PREROUTING -s ROBOT_IP ! -d LAN_NET -p tcp -m multiport --dports 80,443 \
     -j REDIRECT --to-ports PROXY_PORT
   ```
   It also enables IP forwarding and adds `MASQUERADE` for `ROBOT_IP`, which is only used
   when this host is the robot's default gateway (see the fallback below). `LAN_NET` is
   taken from the network interface unless you set `lan_subnet`.
3. **Proxy → cloud.** The proxy connects to 360 from the HA host using its normal default
   route. The robot's push channel (port 80) is pointed at `HA_IP` by the proxy itself, so
   no extra rule is needed for it.

Replies go straight from the HA host to the robot on the LAN and never pass the router.
That asymmetry is expected; it is why the router rule below needs a *sloppy* state type.

### pfSense

1. **Aliases** (*Firewall → Aliases*): host alias `S8_ROBOT` = `ROBOT_IP`; port alias
   `S8_PROXY_PORTS` = `80 443`.
2. **Gateway** (*System → Routing → Gateways → Add*): interface `LAN`, gateway `HA_IP`,
   name e.g. `S8PROXY_HA`, monitor IP `HA_IP` (default).
3. **Firewall rule** (*Firewall → Rules → LAN*), **above** the LAN default-allow rule:
   - Action `Pass`, protocol `TCP`, source `S8_ROBOT`.
   - Destination: **invert match** + `LAN net`, port `S8_PROXY_PORTS`.
   - Advanced → **Gateway** `S8PROXY_HA`.
   - Advanced → **State type `Sloppy`**. The robot and the HA host share the LAN, so
     pfSense only sees the robot→Internet half of each connection; with the default
     state type it drops the connection after a few packets.
4. **Fail-open when the HA host is down** (*System → Advanced → Miscellaneous*): leave
   **"Skip rules when gateway is down"** unchecked. When `S8PROXY_HA` is marked down,
   pfSense ignores the rule's gateway and the robot talks to 360 directly (the 360 app
   keeps working).
5. **Reset states** after changing the rule (*Diagnostics → States*, filter by
   `ROBOT_IP`, kill), otherwise existing connections keep their old path.

Rollback: set the rule's gateway back to `default` (or disable the rule) and reset the
robot's states.

### Other routers

Any router with **source-based policy routing** works the same way: "TCP from `ROBOT_IP`
to non-LAN destinations on ports 80/443 → next hop `HA_IP`", with loose/sloppy state
tracking for that rule. Examples for OPNsense, OpenWrt, MikroTik, UniFi and Linux routers,
the fallback for routers without policy routing (the HA host as the robot's DHCP gateway),
and troubleshooting are in
[docs/ROUTING.md](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/docs/ROUTING.md).

## Options

| Option | Default | Description |
|---|---|---|
| `local_proxy_ip` | auto | HA host address the robot can reach (advertised as push server). Empty = address of the default-route interface. |
| `robot_port` | 80 | Local port for the robot's push connection; must be free on the host. |
| `proxy_port` | 8080 | mitmproxy transparent listener; the robot's 80/443 is redirected here. |
| `block_update` | true | Block robot firmware updates. |
| `bridge_bind` | 127.0.0.1 | Bridge listen address. Loopback is enough for the integration on this host. |
| `bridge_port` | 8787 | Bridge API port (the integration uses 8787). |
| `bridge_token` | – | Bearer token; required if `bridge_bind` is not loopback. |
| `enable_commands` | false | Allow robot commands (start, dock, zones, settings). |
| `enable_unverified` | false | Also allow commands not yet verified on a real S8. |
| `enable_map_restore` | false | Allow restoring saved multi-floor maps to the robot. |
| `auto_restore_pinned` | false | Automatically restore the pinned home map. |
| `rooms_local` | false | Serve room settings from the bridge (experimental). |
| `area_setting_mode` | local | `local`, `merge` or `off` for the robot's area-setting requests. |
| `status_poll` | 120 | Seconds between status polls. |
| `path_poll` | 4 | Seconds between path polls while cleaning. |
| `force_plain_push` | true | Only plain port-80 push endpoints for the robot (`S8_FORCE_PLAIN_PUSH`). |
| `cloud_mode` | off | `off`, `fallback` or `local` registration handling (`S8_CLOUD_MODE`). |
| `wake_method` | start_pause | Auto-wake method: `start_pause` or `dock_stop` (unverified). |
| `schedule_write_dormant` | false | Try schedule writes without waking the robot (unverified). |
| `manage_iptables` | false | Install the redirect/NAT rules above; removed on stop. Needs `robot_ip`. |
| `robot_ip` | – | The robot's LAN address. |
| `interface` | auto | Host interface for the robot's NAT; empty = default-route interface. |
| `lan_subnet` | auto | Subnet excluded from the redirect (CIDR); empty = subnet of `interface`. |
| `log_level` | info | Proxy log level. |

Host ports in use: `proxy_port`, `robot_port`, 4468 (proxy local control, loopback only),
`bridge_port`. Run only one of the stable and dev add-ons at a time.

## Safety

- **Commands are off by default.** With `enable_commands` off the add-on is read-only:
  status, maps, history. Turn it on only when the robot's data is arriving.
- **Unverified commands** (`enable_unverified`, `dock_stop`, `schedule_write_dormant`) have
  not been tested on a real S8. Use them only while you watch the robot.
- Start, zone cleaning and auto-wake are refused unless the robot is docked or inside a
  room of its saved map. Auto-wake may make the robot move briefly.
- Zone and room writes are snapshotted first and can be undone.
- `enable_map_restore` and `auto_restore_pinned` write the robot's map; keep them off
  unless you need multi-floor maps.
- If the add-on or the HA host is down, a router set up as above fails open and the robot
  uses 360's cloud directly.

More: [README](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/README.md) ·
[Operations](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/docs/OPERATIONS.md) ·
[Issues](https://github.com/drwahl/360-Smart-Robot-Hassio/issues)
