# 360 S8 Local add-on

Runs the patched [cn360-proxy](https://github.com/cavefire/cn360-proxy) (pinned commit,
patches and proxy addons from `proxy-patches/`) and the S8 bridge inside Home Assistant OS.
Pair it with the `s8_local` integration (HACS or `custom_components/`).
After setup: add the ready-made **360 S8 robot vacuum** dashboard (Settings → Dashboards → Add dashboard → Community dashboards) and import the [automation blueprints](https://github.com/drwahl/360-Smart-Robot-Hassio#blueprints).

## Network

The add-on uses the host network. The robot's traffic must reach the HA host:

1. Policy-route the robot (`<robot IP>`) via the HA host (`<HA host IP>`) on your router,
   or make the HA host its gateway.
2. Redirect the robot's TCP 80/443 to the proxy port (default 8080). Either enable
   `manage_iptables` (+ `robot_ip`, optional `interface` / `lan_subnet`) or add the rules
   yourself. The add-on installs (tagged `-m comment --comment s8-local`, removed again
   when the add-on stops, re-created idempotently on start):
   ```
   iptables -t nat -A PREROUTING -s <robot IP> ! -d <LAN subnet> -p tcp -m multiport --dports 80,443 -j REDIRECT --to-ports 8080
   iptables -t nat -A POSTROUTING -s <robot IP> -o <interface> -j MASQUERADE
   iptables -I DOCKER-USER -s <robot IP> -j ACCEPT      # FORWARD if there is no DOCKER-USER chain
   iptables -I DOCKER-USER -d <robot IP> -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
   ```
   plus `net.ipv4.ip_forward=1`. Only traffic to non-LAN destinations is redirected. The
   MASQUERADE/forward rules are only needed when the HA host is the robot's gateway
   (DHCP fallback); see `docs/ROUTING.md`. The log shows
   `iptables redirect for <robot IP> -> :<proxy_port>`.
3. The robot must trust the proxy's mitmproxy CA (stored in the add-on's `/data/mitmproxy`),
   as with upstream cn360-proxy. Restart the robot once routing is in place.

Ports on the host: 8080 (mitmproxy), `robot_port` (80, robot push socket), 4468 (proxy
local control, loopback only), 8787 (bridge API).

## Options

| Option | Env | Default | |
|---|---|---|---|
| `local_proxy_ip` | `LOCAL_PROXY_IP` | auto | HA host IP the robot can reach. |
| `robot_port` | `ROBOT_PORT` | 80 | Local push-socket port. |
| `proxy_port` | – | 8080 | mitmproxy listen port. |
| `block_update` | `BLOCK_UPDATE` | true | Block robot firmware updates. |
| `bridge_bind` | `S8_BIND` | 127.0.0.1 | Bridge listen address. HA runs on the host network, so loopback works. |
| `bridge_port` | `S8_PORT` | 8787 | Bridge port (the integration uses 8787). |
| `bridge_token` | `S8_TOKEN_FILE` | – | Bearer token; required if `bridge_bind` is not loopback. |
| `enable_commands` | `S8_ENABLE_COMMANDS` | false | Allow robot commands. |
| `enable_unverified` | `S8_ENABLE_UNVERIFIED` | false | Allow commands not yet verified on the S8. |
| `enable_map_restore` | `S8_ENABLE_MAP_RESTORE` | false | Allow multi-story map restore. |
| `auto_restore_pinned` | `S8_AUTO_RESTORE_PINNED` | false | Auto-restore the pinned home map. |
| `rooms_local` | `S8_ROOMS_LOCAL` | false | Serve room settings from the bridge (experimental). |
| `area_setting_mode` | `AREA_SETTING_MODE` | local | `local`, `merge` or `off` (proxy `AreaSetting` addon). |
| `status_poll` | `S8_STATUS_POLL` | 120 | Status poll seconds. |
| `path_poll` | `S8_PATH_POLL` | 4 | Path poll seconds while cleaning. |
| `force_plain_push` | `S8_FORCE_PLAIN_PUSH` | true | Give the robot only plain port-80 push endpoints. |
| `cloud_mode` | `S8_CLOUD_MODE` | off | `off`, `fallback` or `local` (proxy `LocalCloud` addon). |
| `wake_method` | `S8_WAKE_METHOD` | start_pause | `start_pause` or `dock_stop` (*unverified*). |
| `schedule_write_dormant` | `S8_SCHEDULE_WRITE_DORMANT` | false | Try schedule writes without waking (*unverified*). |
| `manage_iptables` | – | false | Add the redirect rules above at start, remove them on stop (needs `robot_ip`). |
| `robot_ip` | – | – | Robot's LAN address (DHCP reservation). |
| `interface` | – | auto | Host interface for MASQUERADE; default: interface of the default route. |
| `lan_subnet` | – | auto | LAN subnet excluded from the redirect; default: the interface's kernel route. |
| `log_level` | `LOG_LEVEL_*` | info | Proxy log level. |

State (SQLite, captured map files, push key, CA) is kept in the add-on's `/data` and
included in HA backups.

Then add the integration: **Settings → Devices & services → Add integration → 360 S8 Local**,
host `127.0.0.1` (or the HA host IP), token = `bridge_token` (any value if unset and loopback).

## Building locally

The Dockerfile is built with the **repository root** as context, so the image contains
exactly the checked-out tree (no clone at build time; only the pinned upstream cn360-proxy
is fetched). From the repo root:

```
docker buildx build --platform linux/amd64 -f addon/s8_local/Dockerfile \
  --build-arg BUILD_FROM=ghcr.io/home-assistant/amd64-base-debian:bookworm \
  -t s8-local-addon:local --load .
```

Released images are built by CI (`.github/workflows/build.yml`) and pulled by the
Supervisor; see the main README's *Development workflow*.
