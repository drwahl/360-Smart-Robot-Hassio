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

1. **Install the add-on** and the **360 S8 Local** integration (HACS → custom repository
   `https://github.com/drwahl/360-Smart-Robot-Hassio`, type *Integration*; restart Home
   Assistant).
2. **Set `robot_ip`** (give the robot a DHCP reservation first) and **start the add-on**.
   The log must show `iptables redirect for <ROBOT_IP> -> :<PROXY_PORT>`. Without
   `robot_ip` the add-on still runs but warns `Set robot_ip to enable the redirect`.
3. **Add the integration**: it is discovered automatically. Open *Settings → Devices &
   services*, click **Configure** on *360 S8 Local* and confirm. Host, port and token
   come from the add-on; nothing to type.
4. **Route the robot to this host at your router** (see *Routing* below and
   [docs/ROUTING.md](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/docs/ROUTING.md)).
   Then reset the router's connection states for the robot, or power-cycle the robot.
5. **Confirm in the log** that the robot arrives: `/list/get`, the robot's push login, and
   status updates. The 360 app keeps working.
6. Continue with **Next steps after setup** below (dashboard and automations).

Defaults: robot commands are **on** (start, pause, resume, dock, schedules, zones,
settings) and map restore is on, but only commands verified on a real S8 are exposed;
`enable_unverified` stays off. Turn `enable_commands` off for a read-only setup.

The bridge always requires a token. Leave `bridge_token` empty and the add-on generates
one on first start (kept in `/data/bridge/token`, never logged) and hands it to Home
Assistant through discovery. To add the integration by hand instead (*Add integration →
360 S8 Local*): host `127.0.0.1`, port `bridge_port`, token = your `bridge_token` (set
one if you need to type it). Home Assistant Core runs on the host network like this
add-on, so `127.0.0.1` reaches the bridge.

## Next steps after setup

1. **Add the dashboard.** *Settings → Dashboards → Add dashboard → Community dashboards →
   360 S8 robot vacuum* (Home Assistant 2026.5+). It is built from your robot's entities:
   status and controls, problem / not-connected banners, the interactive map, schedules,
   settings, consumables with reset buttons and history. To customise it: open it, ⋮ →
   *Edit dashboard* → **Take control**. YAML: `strategy: {type: custom:s8-local}`.
   Older Home Assistant: paste
   [dashboard.yaml](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/docs/dashboard.yaml)
   into a new dashboard's raw configuration editor and replace the placeholder entity ids.
   Details: [README → Dashboard](https://github.com/drwahl/360-Smart-Robot-Hassio#dashboard).
2. **Import the automation blueprints** (click a badge, then create an automation from it
   under *Settings → Automations & scenes → Blueprints*):
   - [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fnotify_problem.yaml) **Notify on a robot problem** ([source](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/blueprints/automation/s8_local/notify_problem.yaml))
   - [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fconsumable_low.yaml) **Consumable running low** ([source](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/blueprints/automation/s8_local/consumable_low.yaml))
   - [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fclean_when_away.yaml) **Clean when everyone leaves** ([source](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/blueprints/automation/s8_local/clean_when_away.yaml))
   - [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Frobot_disconnected.yaml) **Robot disconnected from the local proxy** ([source](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/blueprints/automation/s8_local/robot_disconnected.yaml))
   - [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fcleaning_finished.yaml) **Cleaning finished** ([source](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/blueprints/automation/s8_local/cleaning_finished.yaml))

   Details: [README → Blueprints](https://github.com/drwahl/360-Smart-Robot-Hassio#blueprints).
3. **Read the integration guide**:
   [docs/INTEGRATION.md](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/docs/INTEGRATION.md)
   lists every entity and action (with YAML examples), how data is updated, known
   limitations, troubleshooting (debug logging, diagnostics, reconfigure) and removal.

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
| `bridge_port` | 8787 | Bridge API port (sent to the integration by discovery). |
| `bridge_token` | generated | Bearer token. Empty = generated once and kept in `/data/bridge/token`; sent to the integration by discovery. |
| `enable_commands` | true | Allow robot commands (start, pause, dock, schedules, zones, settings); S8-verified commands only unless `enable_unverified`. |
| `enable_unverified` | false | Also allow commands not yet verified on a real S8. |
| `enable_map_restore` | true | Allow restoring saved multi-floor maps to the robot (only on request). |
| `auto_restore_pinned` | false | Automatically restore the pinned home map. |
| `rooms_local` | false | Serve room settings from the bridge (experimental). |
| `area_setting_mode` | local | `local`, `merge` or `off` for the robot's area-setting requests. |
| `status_poll` | 120 | Seconds between status polls. |
| `path_poll` | 4 | Seconds between path polls while cleaning. |
| `force_plain_push` | true | Only plain port-80 push endpoints for the robot (`S8_FORCE_PLAIN_PUSH`). |
| `cloud_mode` | off | `off`, `fallback` or `local` registration handling (`S8_CLOUD_MODE`). |
| `wake_method` | start_pause | Auto-wake method: `start_pause` or `dock_stop` (unverified). |
| `schedule_write_dormant` | false | Try schedule writes without waking the robot (unverified). |
| `manage_iptables` | true | Install the redirect/NAT rules above; removed on stop. Does nothing (warning in the log) until `robot_ip` is set. |
| `robot_ip` | – | The robot's LAN IPv4 address. |
| `interface` | auto | Host interface for the robot's NAT; empty = default-route interface. |
| `lan_subnet` | auto | Subnet excluded from the redirect (CIDR); empty = subnet of `interface`. |
| `log_level` | info | Proxy log level. |

Host ports in use: `proxy_port`, `robot_port`, 4468 (proxy local control, loopback only),
`bridge_port`. Run only one of the stable and dev add-ons at a time.

## Safety

- **Commands are on by default, limited to commands verified on a real S8.** Turn
  `enable_commands` off for a read-only add-on (status, maps, history).
- **Unverified commands** (`enable_unverified`, `dock_stop`, `schedule_write_dormant`) have
  not been tested on a real S8. Use them only while you watch the robot.
- Start, zone cleaning and auto-wake are refused unless the robot is docked or inside a
  room of its saved map. Auto-wake may make the robot move briefly.
- Zone and room writes are snapshotted first and can be undone.
- `enable_map_restore` (on) allows restoring a saved map when you ask for it;
  `auto_restore_pinned` (off) does it automatically. Both write the robot's map.
- If the add-on or the HA host is down, a router set up as above fails open and the robot
  uses 360's cloud directly.

More: [README](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/README.md) ·
[Operations](https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/docs/OPERATIONS.md) ·
[Issues](https://github.com/drwahl/360-Smart-Robot-Hassio/issues)
