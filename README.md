# 360 S8 local bridge

Local control of the 360 Smart S8 robot vacuum from Home Assistant. Two parts:

- **`bridge/`**: a small Python HTTP service that sits next to a patched [`cn360-proxy`](https://github.com/cavefire/cn360-proxy). It decodes the robot's status and map pushes, keeps maps, history, alerts and events in SQLite, and sends commands to the robot through the proxy's local-control port.
- **`custom_components/s8_local/`**: a Home Assistant integration (plus the `custom:s8-map-card` Lovelace card) that talks only to the bridge.

**User guide for the Home Assistant integration** (installation, entities, actions, examples, troubleshooting, removal): [docs/INTEGRATION.md](docs/INTEGRATION.md).

After setup you get a ready-made **[dashboard](#dashboard)** (Settings → Dashboards → Add dashboard → Community dashboards → *360 S8 robot vacuum*) and one-click **[automation blueprints](#blueprints)** (problem alerts, consumables, clean when everyone leaves, robot offline, cleaning finished).

The robot must be routed through the proxy (DNS or policy routing). The proxy still relays traffic to 360's cloud, so the 360 app keeps working; this is **not yet a cloud replacement** (see [Limitations](#limitations)).

## Features

Verified on a real S8 unless marked *unverified*.

- **Integration guide**: every entity, action (with fields and YAML examples), data updates, known limitations, troubleshooting (debug logging, diagnostics) and removal in [docs/INTEGRATION.md](docs/INTEGRATION.md).
- **Dashboard** (`custom:s8-local` dashboard strategy, HA 2026.5+): generated from the robot's entities, no YAML; static [`docs/dashboard.yaml`](docs/dashboard.yaml) for older HA. See [Dashboard](#dashboard).
- **Automation blueprints**: problem, consumable low, clean when everyone leaves, robot disconnected, cleaning finished, with import badges. See [Blueprints](#blueprints).
- **Vacuum entity**: start, pause/stop, resume, return to dock, live state, battery. A dormant robot is woken by start/dock.
- **Map**: the robot's LZ4 map, rooms, zones and dock rendered as a camera entity, in the app's orientation; every map id and revision stored.
- **Interactive map card** (`custom:s8-map-card`): rooms, no-go / mop-only zones, virtual walls, dock and robot; draw, label, delete and undo zones (admins only); zone clean by drawing boxes; room selection.
- **Live cleaning path**: while the robot cleans (or is paused / returning) the bridge polls its path (`21011`, read-only) every `S8_PATH_POLL` s (default 4), fetching only new 1024-point pages; finished runs are kept (downsampled to ≤5000 points, last 30). `GET /api/path`; the map card draws the path and a robot marker and refreshes every 3 s while cleaning. *Unverified on a long run.*
- **Restricted zones**: add/delete no-go, mop-only and wall zones (`s8_local.add_zone`, `delete_zone`, `undo_zone_change`). The previous zone list is snapshotted before every write.
- **Zone clean** (`s8_local.clean_area`): clean inside up to five boxes.
- **Robot schedules**: one switch per cleaning schedule plus a do-not-disturb switch; `s8_local.add_schedule`, `update_schedule`, `delete_schedule`, `set_do_not_disturb`. Schedules are stored on the robot. Each one keeps a stable id, so deleting one doesn't move another onto its switch.
- **Multi-story maps**: list, rename and restore saved maps (`select.*_multi_story_map`, `s8_local.rename_map`). The proxy captures each map file the robot downloads; restore serves it locally and needs the robot docked.
- **Map lifecycle**: the robot re-pushes and refines its map after every run; those are revisions of the same map, deduplicated on geometry and bounded per map (`GET /api/stories/{id}/revisions`). Pin a **home map** per floor (`s8_local.pin_map`); if the robot starts a new map or loses its map, the alert names the pinned map to restore and `s8_local.restore_pinned_map` restores it (robot docked). Throwaway maps are hidden from the map list automatically (`s8_local.hide_map` / unhide; `/api/stories?all=1` shows everything). Auto-restore of the pinned map exists but is off (`S8_AUTO_RESTORE_PINNED`).
- **Rooms (local)** (*unverified*, `S8_ROOMS_LOCAL=true` + `S8_ENABLE_COMMANDS=true` + `S8_ENABLE_UNVERIFIED=true` until live-tested). Room names and per-room suction / mop water / passes live in 360's cloud; the robot fetches them (`POST /clean/record/getAreaSetting`) after a `26100` push. The proxy addon `proxy-patches/AreaSetting.py` records 360's answers in the bridge and, once HA has changed something, answers the robot from the bridge (`GET /api/proxy/area_setting?cleanId=`; `AREA_SETTING_MODE=merge` keeps asking 360 and merges instead). Bridge API: `GET /api/rooms/settings`, `POST /api/rooms/<id>` `{name?, suction?, water?, passes?}`, `POST /api/rooms/restore[/<snapshot>]` (undo), `POST /api/rooms/clean` `{rooms: [ids]}` (sets `activeIds` for ~5 min, then `26100 start`, like the app; refused off the saved map). HA: `s8_local.rename_room`, `s8_local.set_room`, `s8_local.undo_room_change`; `vacuum.clean_area` / the map card's room clean use this path when enabled, else `21005 areaClean`. The bridge refuses writes until it has seen 360's settings for the map once (open the room settings in the app and save), so other rooms are never reset to defaults.
- **Problem alerts**: faults and notices from the robot, mapped to text from 360's own error table (`bridge/error_codes.json`). Appear as `binary_sensor.*_problem`, persistent notifications and an `s8_local_alert` event (`source`, `code`, `category`, `message`) for automations. The robot is also flagged **lost** when it reports no map at position 0,0. If cleaning changes from `sweep` to `pause` without a reported fault or a recent HA/app pause command, the bridge emits a one-shot inferred `stuck` alert after a 20-second command grace period. This is a fallback suspicion, not a confirmed stuck code; if the bridge missed the start of cleaning, it only considers pause commands from the preceding five minutes.
- **Map safety**: start, zone clean and auto-wake are refused unless the robot is docked or inside a room of its saved map, and HA alerts you when the robot replaces or drops its active map. See [Safety](#safety).
- **Event log**: mode and map changes, notices, alerts and commands with their source (HA, 360 cloud, robot), kept for 30 days (`/api/events`, `sensor.*_last_event`).
- **Consumables**: filter, main brush, side brush and sensor remaining %, with reset buttons. Resets only change the bridge's baseline, not the robot's counter.
- **History**: last-clean sensor, recorded from status transitions while the bridge runs. Older cloud history is not imported.
- **Settings**: carpet boost switch; auto-wake switch (wake a dormant robot before settings, schedule, room or zone writes and zone clean).
- *Unverified* (hidden unless `S8_ENABLE_UNVERIFIED=true`): room cleaning (`vacuum.clean_area` segments), spot and edge clean, find robot (sound), restart robot, suction level, LED, gentle edges, carpet deep clean and recognition, kitchen last, hallways twice, voice volume.

## Setup

### 1. Proxy

Run `cn360-proxy` with the patches in `proxy-patches/` (S8 push redirect, frame reassembly, TLS push passthrough, local map-file capture and serving, plain-push steering: `S8_FORCE_PLAIN_PUSH=true` by default gives the robot only port-80 push endpoints from `/list/get` and relays non-TLS push traffic on :443 locally), and route the robot's traffic through it. The bridge connects to the proxy's local-control port (4468): it reads the robot's reports from that stream and sends commands over it.

### 2. Bridge

Requires Python 3.11+ and Pillow (`python3 -m pip install pillow`, or the distribution's `python3-pil`).

```sh
head -c 32 /dev/urandom | base64 > /path/to/private/token && chmod 600 /path/to/private/token
S8_STATE=/path/to/private/state.sqlite3 \
S8_STORY_DIR=/path/to/proxy/story-files \
S8_BIND=<bridge LAN IP> S8_TOKEN_FILE=/path/to/private/token \
S8_ENABLE_COMMANDS=true \
python3 bridge/s8_bridge.py
```

Run it as a service (e.g. systemd) on the proxy host. `GET /api/health` (no token) reports liveness; production deploy, watchdog and fail-open are in [docs/OPERATIONS.md](docs/OPERATIONS.md). It is plain HTTP; firewall port 8787 so only Home Assistant can reach it and never expose it to the Internet.

### 3. Home Assistant

Copy `custom_components/s8_local` to `/config/custom_components/` and restart Home Assistant. Then add the integration under **Settings → Devices & services → Add integration → 360 S8 Local** with the bridge's host and token. (With the add-on, the integration is discovered instead.)

The old `s8_local:` YAML block is deprecated: it is only imported when no 360 S8 Local entry exists yet, and is ignored (with a log warning) otherwise. **Remove it when you move to the add-on**, after the discovered entry is set up.

The map card's JavaScript is registered automatically; no resource entry is needed.

### Configuration (bridge environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `S8_STATE` | `bridge/state.sqlite3` | SQLite store (maps, history, alerts, events, zone snapshots). Back it up before experimenting. |
| `S8_BIND` | `127.0.0.1` | Listen address. A bearer token is required when bound beyond loopback. |
| `S8_PORT` | `8787` | Listen port. |
| `S8_TOKEN_FILE` | – | File with the bearer token Home Assistant uses (owner-only permissions). |
| `S8_PROXY` | `127.0.0.1` | Host of the proxy's local-control port. |
| `S8_STORY_DIR` | – | Directory where the proxy stores captured multi-story map files. |
| `S8_ENABLE_COMMANDS` | `false` | Allow robot commands (start/pause/dock, schedules, zones, zone clean). Read-only without it. |
| `S8_ENABLE_UNVERIFIED` | `false` | Also allow commands not yet verified on the S8. |
| `S8_ENABLE_MAP_RESTORE` | `false` | Allow restoring a saved multi-story map. |
| `S8_STATUS_POLL` | `120` | Seconds between status polls when the robot is quiet. |
| `S8_CODE_TABLE` | `bridge/error_codes.json` | Error/notice code table. |
| `S8_PATH_POLL` | `4` | Seconds between cleaning-path polls while the robot is cleaning. |
| `S8_AUTO_RESTORE_PINNED` | `false` | Restore the pinned home map automatically (once docked) after the robot replaces or loses its map. |
| `S8_ROOMS_LOCAL` | `false` | Serve room names / per-room settings to the robot from the bridge (experimental, needs `S8_ENABLE_UNVERIFIED`). |
| `S8_WAKE_METHOD` | `start_pause` | How auto-wake wakes a dormant robot: `start_pause` (start, pause as soon as the start is acked) or `dock_stop` (return-to-dock, stop on its ack; *unverified*). |
| `S8_SCHEDULE_WRITE_DORMANT` | `false` | Try schedule writes on a dormant robot without waking it; fall back to auto-wake (or the asleep error) if it doesn't take (*unverified*). |

## Dashboard

The integration ships a **dashboard strategy** that builds a complete robot dashboard from whatever entities your robot has: status tile with start/pause/dock, battery, mode, last event, last clean, area and time, problem and *not connected* banners, the interactive map with the floor select and restricted zones, one switch per robot schedule plus do-not-disturb, carpet boost and auto-wake, consumable gauges with confirmation-guarded reset buttons, a 24 h history graph and a 3-day logbook, plus a full-screen *Map* view. Entities are found through the entity registry (by unique id), so renamed devices and entities keep working. Unverified features (spot/edge clean, find, restart, voice volume, LED and the other unverified settings) appear only while they are available (`S8_ENABLE_UNVERIFIED=true`).

- **Home Assistant 2026.5+**: *Settings → Dashboards → Add dashboard → Community dashboards → 360 S8 robot vacuum*. The script is loaded automatically with the integration (no resource to add).
- **YAML** (any version with dashboard strategies; raw configuration editor or a YAML dashboard):

  ```yaml
  strategy:
    type: custom:s8-local
    # device_id: 0123456789abcdef   # optional; default: the first 360 S8 device
  ```

- **Customise**: open the dashboard, ⋮ → *Edit dashboard* → **Take control**. That copies the generated layout into a normal, editable dashboard (it no longer updates when entities change).
- **Older Home Assistant / hand-made dashboards**: [`docs/dashboard.yaml`](docs/dashboard.yaml) is the same layout as a static example. Replace the placeholder ids (`vacuum.my_robot`, `sensor.my_robot_*`, ...) with yours from the device page and paste it into the raw configuration editor.

The map card alone: `type: custom:s8-map-card` (`title`, `max_height` optional).

## Blueprints

Automation blueprints in [`blueprints/automation/s8_local/`](blueprints/automation/s8_local/); the entity inputs only offer this integration's entities. Import with the badge, then *Settings → Automations & scenes → Blueprints*. Notification inputs are actions, so any notifier works; use `{{ message }}` and `{{ title }}` in their data.

- **Notify on a robot problem**: error state + last event; optional persistent notification.

  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fnotify_problem.yaml)

- **Consumable running low**: filter / brushes / sensors below a threshold (default 10 %), at most once a day, naming the part.

  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fconsumable_low.yaml)

- **Clean when everyone leaves**: `zone.home` empty or chosen people away; only when docked with enough battery, in a time window / weekdays, optionally once a day (Last clean sensor).

  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fclean_when_away.yaml)

- **Robot disconnected from the local proxy**: *Robot connected* not `True` for N minutes; points at the add-on log and router routing.

  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Frobot_disconnected.yaml)

- **Cleaning finished**: back on the dock after cleaning/returning, with area and time of the run.

  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fcleaning_finished.yaml)

A *bin / maintenance after N cleans* reminder is not included: the integration has no per-clean counter sensor yet (the bridge's history only feeds *Last clean*).

Example automation for raw alert events:

```yaml
trigger:
  - platform: event
    event_type: s8_local_alert
    event_data: {category: stuck}
action:
  - action: notify.notify
    data: {message: "Robot vacuum: {{ trigger.event.data.message }}"}
```

## Safety

- **Never start the robot where it can't localise** (off its saved map, in an unmapped room, carried somewhere else). The S8 then builds a new map and drops the saved one, along with rooms, zones and schedules that depend on it.
- The bridge **refuses by default**: start, zone clean and auto-wake only run when the robot is docked or its last position is inside a room of its saved map. The bridge API accepts `force: true` (e.g. `vacuum.send_command` with `command: start`, `params: {force: true}`) to override; use it only when you know the robot is somewhere it can localise. Return to dock is always allowed.
- Auto-wake (off by default) wakes a dormant robot with start then pause (or dock then stop, `S8_WAKE_METHOD=dock_stop`), sent as soon as the robot acks the first command, so it may move briefly.
- Every zone write is snapshotted first; `s8_local.undo_zone_change` restores the previous list.
- Commands are off unless `S8_ENABLE_COMMANDS=true`; unverified ones also need `S8_ENABLE_UNVERIFIED=true`.

## Bridge API

All endpoints need `Authorization: Bearer <token>` when bound beyond loopback. Reads: `/api/status`, `/api/maps`, `/api/maps/current.json|png`, `/api/maps/{id}/revisions`, `/api/revisions/{id}.json`, `/api/stories`, `/api/stories/{id}.png`, `/api/rooms`, `/api/zones`, `/api/schedule`, `/api/history`, `/api/materials`, `/api/alerts`, `/api/alerts/wait` (long-poll), `/api/events`, `/api/card`. Writes (POST): `/api/command/{action}`, `/api/setting/{name}`, `/api/schedule/{add|dnd|<index>/update|<index>/delete}`, `/api/zones/...`, `/api/clean_areas`, `/api/stories/{id}/name|restore`, `/api/materials/{name}/reset`.

## Development

At-robot checklist for everything not yet verified on the S8: [docs/LIVE_TEST_PLAN.md](docs/LIVE_TEST_PLAN.md). Run all tests with `./run_tests.sh`.

```sh
./run_tests.sh   # bridge, proxy-patches, card tests + integration compile check
```

CI runs it on every push (`.github/workflows/test.yml`). Tests use synthetic data; **never commit real map captures, serial numbers, IPs, tokens or push keys**.

## Limitations

- The proxy still needs 360's push key, registration and cloud connections; a fully local mode is not implemented.
- Room names and per-room settings are edited in the 360 app (they live in 360's cloud).
- Consumable resets change only the bridge's baseline.
- Error-code meanings come from 360's table shared across models, not an S8-specific one.
- Schedule weekday numbering assumes 0 = Sunday.

## Installation (add-on / HACS)

**Requires Home Assistant 2026.10 or newer** for the integration (it uses the `probatio` schemas introduced there; `hacs.json` enforces it).

- **Add-on (HAOS / supervised)**: Settings → Add-ons → Add-on store → ⋮ → Repositories → add `https://github.com/drwahl/360-Smart-Robot-Hassio`, install **360 S8 Local** (stable) or **360 S8 Local (dev)** (tracks `main`, experimental; enable *Advanced mode* in your user profile to see it). Both pull prebuilt images from ghcr.io (amd64, aarch64), so installs and updates don't build on the HA host. The image contains the pinned cn360-proxy with `proxy-patches/` plus the bridge, maps options to the `S8_*` variables above and keeps state in the add-on's `/data`. Set `robot_ip` and start it: `manage_iptables` (on by default) redirects the robot's TCP 80/443 to port 8080 once `robot_ip` is set; route the robot through the HA host at your router. Commands (S8-verified only) and map restore are on by default; the bridge token is generated on first start unless `bridge_token` is set. See the add-on's Documentation tab ([`addon/s8_local/DOCS.md`](addon/s8_local/DOCS.md)) and [`docs/ROUTING.md`](docs/ROUTING.md). Install only one of the two add-ons at a time.
- **Integration (HACS)**: HACS → Integrations → ⋮ → Custom repositories → add this repo as *Integration*, install **360 S8 Local** (HACS offers the GitHub releases = stable; to follow development pick the `main` branch under *Redownload → version*), restart. With the add-on running the integration is discovered: *Settings → Devices & services* → **Configure** on *360 S8 Local* (host, port and token come from the add-on through Supervisor discovery). Without the add-on, add it manually with the bridge's host, port (default 8787) and token.
- **Proxy only**: `scripts/apply-proxy-patches.sh <dir>` produces a patched cn360-proxy tree for the upstream Docker setup.

## Development workflow

Two channels, both installable from the same add-on repository:

| Channel | Add-on | Branch | Images | Version |
|---|---|---|---|---|
| dev | `s8_local_dev` (*360 S8 Local (dev)*, experimental) | `main` | `ghcr.io/drwahl/{arch}-addon-s8_local_dev` | `X.Y.(Z+1)-dev.N`, set by CI |
| stable | `s8_local` (*360 S8 Local*) | `stable` | `ghcr.io/drwahl/{arch}-addon-s8_local` | `X.Y.Z`, set by `scripts/release.sh` |

- `addon/s8_local/` is the single source (`Dockerfile`, `run.sh`, `s8-iptables.sh`, `config.yaml`, `DOCS.md`, `translations/`). `addon/s8_local_dev/` is generated from it by `scripts/sync_dev_addon.py`; `./run_tests.sh` fails if they drift. After editing the stable add-on's metadata or docs, run `python3 scripts/sync_dev_addon.py` and commit both.
- Images are built from the repository root (`docker buildx build -f addon/s8_local/Dockerfile .`), so an image contains exactly the commit it was built from.
- **Dev:** push to `main` → `.github/workflows/build.yml` runs the tests, builds amd64 + aarch64 images (buildx + QEMU) tagged `X.Y.(Z+1)-dev.<run number>` (Z = current stable patch), pushes them to ghcr.io, then commits that version into `addon/s8_local_dev/config.yaml` as `github-actions[bot]` with `[skip ci]`. The Supervisor reads the version from the repository, so this bump commit is what makes **Update** appear on the dev add-on in Home Assistant (Settings → Add-ons → 360 S8 Local (dev); *Check for updates* in the store if you don't want to wait). Pull before your next commit (`git pull --rebase`) to pick up the bump.
- **Stable:** on `main`, `scripts/release.sh X.Y.Z` sets the version in `addon/s8_local/config.yaml` and `custom_components/s8_local/manifest.json`, runs the tests, commits, merges `main` into `stable` (`--no-ff`) and tags `vX.Y.Z` on `stable`. It pushes nothing unless given `--push` (or push yourself: `git push origin main stable vX.Y.Z`). The tag push builds the stable images (fails if `X.Y.Z` images already exist or the tag isn't on `stable` / doesn't match `config.yaml`) and creates the GitHub release that HACS offers.
- One-time GitHub setup: after the first image push, make the two ghcr.io packages (four images) public (*Package settings → Change visibility*) so the Supervisor can pull them without credentials; allow *Read and write* workflow permissions (*Settings → Actions → General*) if the bump commit can't push. If `main` gets branch protection, let `github-actions[bot]` push or the dev bump fails.
