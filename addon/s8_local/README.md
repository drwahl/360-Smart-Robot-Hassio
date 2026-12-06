# 360 S8 Local add-on

Runs the patched [cn360-proxy](https://github.com/cavefire/cn360-proxy) (pinned commit,
patches and proxy addons from `proxy-patches/`) and the S8 bridge inside Home Assistant OS.
Pair it with the `s8_local` integration (HACS or `custom_components/`).

## Network

The add-on uses the host network. The robot's traffic must reach the HA host:

1. Policy-route the robot (`<robot IP>`) via the HA host (`<HA host IP>`) on your router,
   or make the HA host its gateway.
2. Redirect the robot's TCP 80/443 to the proxy port (default 8080). Either enable
   `manage_iptables` (+ `robot_ip`, optional `interface`) or add the rules yourself:
   ```
   iptables -t nat -A PREROUTING -s <robot IP> -p tcp --dport 80  -j REDIRECT --to-port 8080
   iptables -t nat -A PREROUTING -s <robot IP> -p tcp --dport 443 -j REDIRECT --to-port 8080
   iptables -t nat -A POSTROUTING -s <robot IP> -o <interface> -j MASQUERADE
   ```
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
| `manage_iptables` | – | false | Add the redirect rules above at start (needs `robot_ip`). |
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
