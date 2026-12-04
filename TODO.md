# TODO

Status as of 2026-12-04 (evening). Items are roughly in priority order within each section.

## Needs someone at the robot

- [ ] **Capture an app map edit** (blocks map editing below). In the 360 app, rename a room to "Test" and back; optionally add a no-go zone and delete it. The proxy records the traffic; we then extract the room/zone write command(s).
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

- [ ] Decode the room/zone write format from the app capture above.
- [ ] Bridge API: rename room, split/merge rooms, edit room outline, add/remove no-go zone, virtual wall, mop-only zone. Snapshot the map (story file + 20002 data) before every write; one-click undo.
- [ ] Home Assistant UI: a map card/panel to pick rooms for cleaning and to draw/edit rooms and zones (in the app's orientation). Evaluate an existing vacuum map card vs. a small custom panel.
- [ ] Per-room settings (suction, water, passes) if the S8 supports them.

## Home Assistant integration

Done today: `vacuum` entity (start/pause/resume/dock verified on the S8), map camera in app orientation, multi-story map select with local restore (verified), problem alerts + notifications + `s8_local_alert` event, error-code table from 360's app, asleep sensor with fail-fast commands, robot schedules (switches + add/update/delete/DND services, write-tested live), settings switches/number, consumable reset buttons, last-clean history sensor, room segments for `vacuum.clean_area`.

- [ ] **Stable schedule identity.** Schedule switches are keyed by position among the robot's schedules; deleting an earlier one shifts the others onto different switches. Key by content instead (or keep an id map in the bridge).
- [ ] Example dashboard in the README (tile + vacuum commands, map, status, schedules, consumables).
- [ ] Consumable reset on the robot itself (see Cloud independence); today the buttons only reset HA's baseline.
- [ ] Translations / `strings.json` for the config flow and service descriptions.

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
- [ ] CI: run `bridge` unit tests (27 tests today).
- [ ] Publish to GitHub (all commits are local only; re-check for private data before pushing).

## Known caveats

- Error-code meanings come from 360's shared app table (`errorInfo_us.json`), not an S8-specific source.
- Cleaning history starts from when the bridge began running; old cloud history is not imported (by choice).
- The 360 app's "in use" map label can lag after a local map restore.
- While asleep (idle off the charger) the robot ignores settings; start/dock wake it. Auto-wake (off by default) wakes it with start then pause, so it may move briefly.
- Schedule weekday numbering assumes 0 = Sunday (matches the app's "every day" lists; not yet confirmed with a single-day schedule).
