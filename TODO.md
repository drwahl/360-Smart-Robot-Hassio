# TODO

Status as of 2026-12-06. Items are roughly in priority order within each section. Most open items now need a live test at the robot; the step-by-step checklist is [`docs/LIVE_TEST_PLAN.md`](docs/LIVE_TEST_PLAN.md).

## Needs someone at the robot

- [x] **Capture an app map edit.** Zones go straight to the robot (`30000` composite `21003` zone list + `21023` enabled ids). Room renames and per-room suction/water/passes are saved in 360's cloud: the robot gets `26100 areaModify` and fetches `/clean/record/getAreaSetting` through the proxy.
- [x] **Remote wake.** No dedicated wake command exists. While dormant the robot answers reads and pause, ignores settings, and is woken by start (~19-30 s) or dock. Settings/schedule/zone writes fail fast or, with `switch.*_auto_wake` on, wake it first.
- [x] **Real fault test.** Negative fault codes (e.g. `-2605`) alert, notify and auto-clear; positive aliases removed from `error_codes.json`.
- [ ] **Auto-wake movement.** Code done: stop is sent as soon as the wake command is acked (or the robot reports awake), with `S8_WAKE_METHOD=start_pause|dock_stop`. Live: compare how far the robot moves with each method.
- [ ] **Dormant schedule write.** Code done: `S8_SCHEDULE_WRITE_DORMANT=true` tries `21001` without waking and falls back to auto-wake. Live: confirm whether the robot accepts it; if so, make it the default.
- [ ] **Verify the built-but-hidden commands** (`S8_ENABLE_UNVERIFIED=true`, test each, then set `verified_on_s8=True` in `bridge/s8_commands.py`):
  - [ ] Room cleaning (`21005 areaClean`). The `21023` + `21005 appointClean` composite fallback has no builder yet; needs an app capture if `areaClean` is ignored.
  - [ ] Spot clean, edge clean.
  - [ ] Fan speed / suction (`21022`; value names are a guess).
  - [ ] Settings (`21024`): LED, gentle edges, carpet deep clean, carpet recognition, kitchen-last, hallways-twice, voice volume.
  - [ ] Find robot (`21020 {ctrlCode:3010}`, from the S6 integration) and reboot (`21024 {cmd:reboot}`, from the S6 app); HA buttons stay unavailable until enabled.
- [ ] **Schedule with rooms / suction.** Create a room-specific schedule from HA and confirm the robot runs it.
- [ ] **Zone cleaning** (`s8_local.clean_area`, `30000` composite of `21023` extraAreas + `21005 reAppointClean`, from an app capture): live-check a run. (`21032` isn't needed.)
- [ ] **Zone writes and zone clean while asleep**: code done (same auto-wake / fail-fast handling as other writes); live-test.

## Map editing

- [x] Decode the room/zone write format; zones add/delete/undo with snapshots; interactive map card.
- [ ] **Rooms (local)**: code merged (bridge-owned area settings served via `proxy-patches/AreaSetting.py`, `26100` from the bridge, HA rename/set/undo); gated by `S8_ROOMS_LOCAL` + unverified. Live-test, then decide whether the bridge or 360 is authoritative.
- [ ] Split/merge rooms, edit room outlines (format not captured yet). Map card outline editing depends on this.
- [ ] Map card: room-clean button works once room cleaning is verified.
- [x] Map card: live robot position and cleaning path (`21011` polling). Unverified on a long run.

## Map safety / troubleshooting

- [x] Start / zone clean / auto-wake refused off the saved map; map replaced/lost alerts; 30-day event log; proxy file logging.
- [x] Map lifecycle: revisions vs. new maps, pinned home map + restore, stale maps hidden.
- [x] AGENTS.md for future development.
- [ ] Re-check zones and room names on the restored older map.
- [ ] Multi-robot support in proxy, bridge and integration.

## Home Assistant integration

- [x] Stable schedule identity (bridge-tracked ids + registry migration).
- [x] Example dashboard in the README; translations / `strings.json`.
- [ ] Dashboard strategy `custom:s8-local` (Community dashboards, HA 2026.5+) + static `docs/dashboard.yaml`. Code done and node-tested (entity discovery by unique_id, multi-device, unverified entities only when available); live-test pending: create it from *Add dashboard*, check non-admin user (display-registry fallback), *Take control*.
- [ ] Automation blueprints (`blueprints/automation/s8_local/`: problem, consumable low, clean when away, robot disconnected, cleaning finished). Validated with HA's blueprint + automation schema in CI; live-test pending (import badges, one real trigger each). Bin/maintenance-after-N-cleans needs a clean-count sensor first.
- [x] Discoverability: dashboard + blueprints in the README intro/features, add-on DOCS *Next steps after setup* (absolute links/badges), add-on store README, discovery confirm text, OPERATIONS cutover step 9; `scripts/check_blueprints.py` fails if a blueprint lacks a README.md or DOCS.md import badge.
- [x] Device name is HA's own (user-editable); `s8_local.rename_map` names saved maps and is covered by tests.
- [ ] Consumable reset on the robot itself (see Cloud independence); today the buttons only reset HA's baseline.
- [ ] Integration icon / brand (deferred).

## Reliability

- [x] Proxy: frame reassembly; TLS push passthrough.
- [ ] **Local control after reboot.** Code done (`S8_FORCE_PLAIN_PUSH`, default on, `proxy-patches/PushSteering.py`): `/list/get` is steered to port-80 endpoints (so the proxy's own cloud socket also uses :80; before, it opened plain TCP to a TLS-only :443 endpoint), and non-TLS push connections to known push IPs on :443 are relayed locally. Live: deploy, reboot the robot, confirm local commands work immediately and the proxy logs forwarded cloud messages.
- [ ] **Start/dock latency.** Instrumented: `latency` events (send → ack → first mode change, `latency_ms`) in the event log. Live: run start/dock a few times and read `/api/events`.
- [ ] **Health-based fail-open.** Built: `GET /api/health`, `deploy/s8_health.py`, compose healthcheck, `s8-watchdog` systemd timer (restart; optional fail-open that stops answering the pfSense gateway monitor). Deploy and configure pfSense per `docs/OPERATIONS.md`.
- [ ] **Lean flow retention.** Built: `deploy/start-mitmdump.sh` + compose override (mitmdump, no flow saving). Deploy and confirm push, story capture and area settings still work.
- [ ] Long-run soak: cloud socket reconnects, push-key rotation on robot reboot, memory growth.
- [ ] Clean up `*.pre-*` backup files on the proxy host (commands in `docs/OPERATIONS.md`).

## Cloud independence

Design and findings: [`docs/CLOUD_INDEPENDENCE.md`](docs/CLOUD_INDEPENDENCE.md).

- [ ] **Local registration.** Built behind `S8_CLOUD_MODE=off|fallback|local` (default off; `proxy-patches/LocalCloud.py` + EchoServer login/keepalive answers). Live-test:
  - [ ] robot binds with a proxy-generated pushKey/sid (`/clean/dev/register`)
  - [ ] local `/list/get`, `/clean/dev/sync`, commonconfig, consume/modelalias with the WAN blocked
  - [ ] local `0x0002` login reply and `0x0000` keepalives with no cloud socket; whether the `21006` heartbeat needs an answer
  - [ ] fallback: cloud first, local on connect error/timeout; recovery when the cloud returns
  - [ ] bridge commands in `local` mode
- [x] Decide cloud fallback behaviour: default off; `fallback` = 360 first, local on failure (app keeps working); `local` = fully local (app stops working).
- [x] Map files: no OSS upload seen; only story GETs (captured/served by StoryFiles). Caveat: `changeMap` to a never-captured map still needs 360.
- [ ] Consumable reset on the robot: `POST /clean/dev/resetmaterial sn=&material=<String>` (S6 decompile); valid `material` values unknown, needs an app capture of a reset.

## Packaging / release

- [x] **Home Assistant add-on**: dev add-on running on HAOS (aarch64) since 2026-12-06; router policy route moved to the HA host; old proxy host stopped as fallback.
- [ ] Add-on: `OSError: [Errno 24] Too many open files` from mitmproxy's accept loop for ~5 min after first start (thousands of log lines/min); gone after a restart. Find the cause (connection loop? low fd limit?) and raise `ulimit -n` in run.sh.
- [ ] Add-on: `could not enable ip_forward` (needed only for the DHCP-gateway routing method); check on HAOS.
- [ ] First stable release (`scripts/release.sh 0.4.0 --push`) after the dev add-on has run for a few days; move the integration to HACS.
- [x] HACS metadata (`hacs.json`, manifest documentation/issue_tracker/codeowners); UI config flow exists.
- [x] Patch set: `scripts/apply-proxy-patches.sh` builds a patched cn360-proxy at the pinned commit; `s8_addons.py` loads any `proxy-patches/` addon not already wired in `HttpHandler.py`. Upstreaming to cavefire/cn360-proxy still open.
- [x] CI runs `./run_tests.sh`, validates add-on metadata and checks the patch applies (workflow hasn't run on GitHub yet).
- [ ] **Publish to GitHub.** Follow [`docs/PUBLISH_AUDIT.md`](docs/PUBLISH_AUDIT.md): history rewrite for host names, real map ids and device names in old commits; decide on the commit author email.

## Known caveats

- Error-code meanings come from 360's shared app table (`errorInfo_us.json`), not an S8-specific source.
- Cleaning history starts from when the bridge began running; old cloud history is not imported (by choice).
- The 360 app's "in use" map label can lag after a local map restore.
- While asleep (idle off the charger) the robot ignores settings; start/dock wake it. Auto-wake (off by default) may move it briefly.
- Room names and per-room settings are edited through the 360 app (cloud) unless **Rooms (local)** is enabled.
- Schedule weekday numbering assumes 0 = Sunday (not yet confirmed with a single-day schedule).
- The robot gets a new map id after re-mapping; stale maps are hidden automatically but stay in `/api/stories?all=1`.
