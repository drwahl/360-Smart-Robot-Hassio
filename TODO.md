# TODO

Status as of 2026-12-04 (late evening). Items are roughly in priority order within each section.

## Needs someone at the robot

- [x] **Capture an app map edit.** Zones go straight to the robot (`30000` composite `21003` zone list + `21023` enabled ids). Room renames and per-room suction/water/passes are saved in 360's cloud: the robot gets `26100 areaModify` and fetches `/clean/record/getAreaSetting` through the proxy.
- [x] **Remote wake.** No dedicated wake command exists. While dormant the robot answers reads (schedule, Wi-Fi) and pause, ignores settings, and is woken by start (~19-30 s) or dock (also queues a return-to-dock). Start/dock now pass through while asleep; settings/schedule writes either fail fast or, with `switch.*_auto_wake` on, wake it with start then pause first (live-tested: 30.5 s, setting accepted).
- [ ] **Auto-wake movement.** Confirm how far the robot moves during the ~2 s between waking and the pause; if it's noticeable, try sending pause earlier (as soon as the start ack arrives) or test whether dock-then-stop wakes it with less movement.
- [ ] Test a schedule write (`21001`) while dormant; if the robot accepts it, drop the auto-wake requirement for schedule changes.
- [x] **Real fault test.** Real fault seen live: `errorState: [-2605]` "cannot reach the specified area" → alert, problem sensor, notification, auto-cleared when the robot cleared it; then notice 5058 "where is the charging dock". S8 uses negative fault codes; positive aliases removed from `error_codes.json`. (Lift/brush-jam tests skipped.)
- [ ] **Verify the built-but-hidden commands** (enable with `S8_ENABLE_UNVERIFIED=true` on the bridge, test each, then mark `verified_on_s8=True` in `bridge/s8_commands.py`):
  - [ ] Room cleaning (`21005 areaClean` via HA segments / `vacuum.clean_area`). The app also uses a `21023` + `21005 appointClean` composite (`30000`); fall back to that if `areaClean` is ignored.
  - [ ] Spot clean, edge clean.
  - [ ] Fan speed / suction (`21022`; S8 value names are a guess: quiet/auto/strong/max).
  - [ ] Settings: LED, gentle edges, carpet deep clean, carpet recognition, kitchen-last, hallways-twice, voice volume (`21024`).
- [ ] **Schedule with rooms / suction.** Create a room-specific schedule from HA and confirm the robot runs it as intended (only whole-home one-offs were write-tested).
- [ ] **Zone cleaning** (`21032`, draw-a-rectangle).
- [ ] Find-robot, reboot.

## Map editing

- [x] Decode the room/zone write format from the app capture.
- [x] **Zones**: add/delete/clear no-go, mop-only no-go and virtual walls (`/api/zones`, `s8_local.add_zone` / `delete_zone` / `undo_zone_change`, `sensor.*_restricted_zones`). Snapshot before every write; undo restores it. Live-tested: robot ok, map push showed the zone after 27 s, undo restored the original.
- [ ] **Rooms (local)**: serve the robot's `/clean/record/getAreaSetting` from the bridge and send `26100 areaModify` ourselves, so HA can rename rooms and set per-room suction/water/passes without 360. Keep 360's copy in sync or decide the bridge is authoritative.
- [ ] Split/merge rooms, edit room outlines (format not captured yet).
- [ ] Zone writes while the robot is asleep: untested (currently gated like other writes).
- [x] **Map card** (`custom:s8-map-card`, on TEST → Vacuum): floor plan in app orientation with rooms, zones, walls and dock; draw no-go / no-mop boxes and walls, tap a zone to label or delete, undo; pending overlay with timer until the robot's map confirms; controls above the map; map height capped (default 60vh, −/＋ per browser). Zone labels stored in the bridge. Edits are admin-only.
- [ ] Map card: room-clean button works once room cleaning is verified on the S8 (see "Verify the built-but-hidden commands").
- [ ] Map card: show the robot's live position and cleaning path.
- [ ] Map card: edit room outlines / split / merge (needs the room write format).
- [ ] Per-room settings (suction, water, passes): supported by the S8 (seen in `getAreaSetting`); part of **Rooms (local)** above.

## Map safety / troubleshooting (from the 2026-12-05 failed schedule)

- [x] Root cause: starting/waking the robot outside its saved map (office, 2026-12-04) made it build new maps; the 2026-12-05 09:00 schedule then failed to relocalise ("no map loaded").
- [x] Start / zone clean / auto-wake refused unless docked or inside a room of the saved map (`force` overrides).
- [x] Alert when the active map is replaced (`new_map`) or dropped (`lost`); app-initiated changeMap is recognised and not alerted.
- [x] Bridge event log (`/api/events`, 30 days; `sensor.*_last_event`) recording mode/map changes, notices, alerts and commands with source (ha / cloud / robot).
- [x] Proxy file logging fixed (was never attached) and rotated (10 x 10 MB); debug RX logging removed.
- [ ] AGENTS.md for future development (write was blocked; needs approval).
- [ ] Re-check zones and the "Room 11"/"Test" name on the restored July 2024 map.
- [ ] Multi-robot support in proxy, bridge and integration.
- [ ] Handle the map the robot updates after every run (revisions vs. new maps; keep the user's chosen map).
- [ ] Live cleaning path on the map card (21011 path points / 20002 updates).

## Home Assistant integration

Done today: `vacuum` entity (start/pause/resume/dock verified on the S8), map camera in app orientation, multi-story map select with local restore (verified), problem alerts + notifications + `s8_local_alert` event, error-code table from 360's app, asleep sensor with fail-fast commands, robot schedules (switches + add/update/delete/DND services, write-tested live), settings switches/number, consumable reset buttons, last-clean history sensor, room segments for `vacuum.clean_area`.

- [ ] **Stable schedule identity.** Schedule switches are keyed by position among the robot's schedules; deleting an earlier one shifts the others onto different switches. Key by content instead (or keep an id map in the bridge).
- [ ] Example dashboard in the README (tile + vacuum commands, map card, status, schedules, consumables).
- [ ] Consumable reset on the robot itself (see Cloud independence); today the buttons only reset HA's baseline.
- [ ] Translations / `strings.json` for the config flow and service descriptions.
- [x] **Names**: device renamed to "Vacuum" via HA's own device name (user-editable, entity ids unchanged); `s8_local.rename_map` names saved maps in the bridge. The 360 app's robot/map names live in the account cloud and aren't visible locally, so they don't sync (by choice).
- [ ] Test `s8_local.rename_map` from HA.
- [ ] The robot gets a new map id (`cleanId`) after re-mapping (e.g. `…1600000300`), so the multi-story list grows with stale entries. Decide how to merge or hide superseded maps.
- [ ] Integration icon / brand (deferred).

## Reliability

- [x] Proxy: reassemble cloud frames and local-control JSON split across 1 KiB reads (large commands like schedules were dropped).
- [x] Proxy: pass the robot's TLS (port 443) push channel through instead of breaking it (robot was stuck offline after a reboot).
- [ ] **Local control after reboot.** When the robot uses the TLS push channel, local commands can't reach it until it falls back to the plain port-80 channel (today that took a power cycle). Options: terminate that TLS channel in the proxy, or steer `/list/get` so the robot only ever gets port-80 endpoints.
- [ ] **Start/dock latency.** Start and dock take 30–70 s; pause is near-instant. Timestamp proxy forward vs. robot ack to confirm it's robot-side.
- [ ] **Health-based fail-open.** If the proxy dies while proxy-host is up, the robot loses cloud. pfSense gateway-down skip only covers proxy-host being unreachable. Add a health check that drops the policy route (or a watchdog that restarts / bypasses).
- [ ] Long-run soak: cloud socket reconnects, push-key rotation on robot reboot, mitmweb flow memory growth.
- [ ] Stop retaining full mitmweb flows in production (memory + sensitive data); keep only what the handlers need.
- [ ] Clean up `*.pre-*` backup files on proxy-host (`python/*.pre-*`, `state.sqlite3.pre-history-fix`) once things are stable.

## Cloud independence

- [ ] Consumable reset on the robot (`/clean/dev/resetmaterial`; valid `material` values unknown, needs an app capture).
- [ ] Map files: the proxy already captures/serves story files locally; confirm nothing else in the map flow needs 360's storage.
- [ ] Replace cloud registration (`/clean/dev/register`, push key, `/list/get`) with a local implementation so the robot works with no Internet.
- [ ] Decide on cloud fallback behaviour once fully local (the app should keep working when local fails).

## Packaging / release

- [ ] Home Assistant add-on running the proxy + bridge inside HAOS (on hold). Move the pfSense policy route target from proxy-host to the HA host.
- [ ] HACS-installable custom integration (`custom_components/s8_local`), config flow from the UI instead of YAML.
- [ ] Upstream or vendor the cn360-proxy patch set (`proxy-patches/`).
- [ ] CI: run `bridge` unit tests (34 today) and the card's node tests (`www/card_*_test.js`).
- [ ] Publish to GitHub (all commits are local only; re-check for private data before pushing).

## Known caveats

- Error-code meanings come from 360's shared app table (`errorInfo_us.json`), not an S8-specific source.
- Cleaning history starts from when the bridge began running; old cloud history is not imported (by choice).
- The 360 app's "in use" map label can lag after a local map restore.
- While asleep (idle off the charger) the robot ignores settings; start/dock wake it. Auto-wake (off by default) wakes it with start then pause, so it may move briefly.
- Room names and per-room settings are still edited through the 360 app (cloud) until **Rooms (local)** lands.
- Schedule weekday numbering assumes 0 = Sunday (matches the app's "every day" lists; not yet confirmed with a single-day schedule).
