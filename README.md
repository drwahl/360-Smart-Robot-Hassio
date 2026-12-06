# 360 S8 local bridge (experimental)

A local state and map/history store for the 360 Smart S8 robot vacuum, paired with a read-only Home Assistant integration. **Not a standalone cloud replacement yet.** It consumes the local-control stream from a patched [`cn360-proxy`](https://github.com/cavefire/cn360-proxy) and the proxy still relays traffic to 360's cloud. The robot must be routed through that proxy. Nothing here sends movement commands.

## Implemented

- Decode the S8's `20002` raw LZ4 map, named rooms, zones and dock position; render a PNG.
- Store each seen map ID and revision in SQLite. Save a copy of `state.sqlite3` before experimenting with map edits.
- **Multi-story maps** (the app's saved-map list). The robot reports the same `mapId` for every saved map; each is identified by its `cleanId` (`<serial>-<unix time the map was created>`). Switching maps in the app sends `infoType 21025 {"cmd":"changeMap","cleanId","downUrl","md5"}`; the robot downloads a gzip map file from 360's object storage, checks the md5, replies `{"code":0}` and starts reporting the new map roughly 100 s later. The app's "in use" label can lag behind the robot.
  - The proxy (`StoryFiles.py`, in the cn360-proxy patch set) captures every map file the robot downloads, so switching to each saved map once in the app makes it restorable locally.
  - The bridge lists maps at `/api/stories`, renders each at `/api/stories/{id}.png`, allows renaming via `POST /api/stories/{id}/name`, and restores with `POST /api/stories/{id}/restore`: the same `changeMap` command, but the download URL is served by the proxy from the local copy. Restore requires the robot to be docked and is disabled unless `S8_ENABLE_MAP_RESTORE=true`.
  - Home Assistant exposes this as `select.<device>_multi_story_map`.
- **Live cleaning path.** While the robot cleans (or is paused / returning), the bridge polls its path (`21011`, read-only, the same request the app makes) every `S8_PATH_POLL` seconds (default 4), fetching only new 1024-point pages. A new `pathID` starts a new run; finished runs are kept in SQLite (downsampled to ≤5000 points, last 30 runs). `GET /api/path[?max=N]` returns the current run, the last finished run and the robot position; `/api/card` includes a compact path, and the map card draws it under the zones with a robot marker, refreshing every 3 s while cleaning.
- Record future cleaning sessions from status transitions. Historical cloud runs are not imported.
- Track filter, brushes and sensor usage and implement a local reset baseline. This changes **Home Assistant's displayed lifetime only**, not the robot's counter; it does not replace the consumable physically.
- **Problem alerts.** The bridge watches `errorState` in every status report and `infoType 20003` notices, keeps an alert history (`/api/alerts`), and pushes new ones to Home Assistant over a long-poll (`/api/alerts/wait`, ~instant). It also flags the robot as **lost** when it reports no map and position 0,0 (seen after a mid-clean reboot). HA gets `binary_sensor.<device>_problem`, a persistent notification per alert, and an `s8_local_alert` event (`source`, `code`, `category`, `message`) for automations. Code meanings come from `bridge/error_codes.json`, generated from 360's own app table (`https://smart.360.cn/clean/errorInfo_us.json`, shared across 360 models; categories are ours). Negative codes are faults (confirmed on the S8: `errorState: [-2605]`), positive codes are notices. Unknown codes still alert as "unknown code N".
- Proxy-side changes needed on top of upstream cn360-proxy are in `proxy-patches/` (S8 push redirect, sync envelope fix, reconnects, local map-file capture/serving, TLS-push passthrough).
- Read-only HA sensors and map camera. The bridge's HTTP API requires a bearer token when bound beyond loopback.
- Pure command builders for selected settings and movement, explicitly marked unverified; the API returns 405 for all robot commands. No no-go/room editing or floor switching is enabled.

## Development

`python3 -m pip install Pillow` (or the distribution's `python3-pil`), then `cd bridge && python3 -m unittest -v test_s8_local`. Tests use a synthetic map; **do not commit real map captures, credentials, or push keys**.

Run `S8_STATE=/private/path/state.sqlite3 S8_BIND=127.0.0.1 python3 bridge/s8_bridge.py` on the same host as `cn360-proxy`. Endpoints: `/api/status`, `/api/maps`, `/api/maps/current.json`, `/api/maps/current.png`, `/api/maps/{id}/revisions`, `/api/revisions/{revision}.json`, `/api/history`, `/api/materials`. `POST /api/materials/{filter|mainBrush|sideBrush|sensor}/reset` updates only the local baseline.

For HA on another host, bind to the proxy host's LAN IP with `S8_BIND` and supply `S8_TOKEN_FILE` (owner-only random token). Restrict port 8787 at the host firewall to HA's IP. It is plain HTTP on the LAN; do not expose it across untrusted networks or the Internet. Install `custom_components/s8_local` under HA `/config/custom_components/`, then add:

```yaml
s8_local:
  host: YOUR_BRIDGE_LAN_IP
  token: !secret s8_local_token
```

`secrets.yaml` should contain `s8_local_token: <random-token>`; restart Home Assistant after configuration check. This is a development deployment, not an add-on installer. It will eventually be bundled to run inside HAOS after the proxy no longer needs proxy-host.

## Remaining before cloud independence / full parity

The patched proxy still needs 360's push key, registration and cloud connections. Local map restore has been verified on the S8 in both directions (robot downloads the proxy-served copy, accepts it, and reports the restored map ~100 s later). Cleaning history begins when this bridge is running; old records require an import. Consumable reset currently affects local display only. Movement, room/zone edit, and mop no-go edit need protocol verification with someone physically present. A health-based direct-cloud fallback for proxy-process failure is not implemented.
