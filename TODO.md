# TODO

Status as of 2026-12-04. Items are roughly in priority order within each section.

## Needs someone at the robot

- [ ] **Capture an app map edit** (blocks map editing below). In the 360 app, rename a room to "Test" and back; optionally add a no-go zone and delete it. The proxy records the traffic; we then extract the room/zone write command(s).
- [ ] **Real fault test.** Mid-clean, lift the robot or jam the main brush. Confirm `binary_sensor.*_problem` turns on with the right message, and record whether `errorState` carries negative (`-2201`) or positive (`2201`) codes on the S8. Then drop the unused sign from `bridge/error_codes.json`.
- [ ] **Room cleaning.** Test `21023` (select rooms) + `21005 {"mode":"smartArea"}` / `areaClean` on the S8.
- [ ] **Zone cleaning.** Test `21032` (draw-a-rectangle clean).
- [ ] **Settings.** Suction (`21022`, S8 enum unknown), water level, LED, volume, carpet boost, etc. (`21024`). Only `setAutoBoost` has been exercised so far.
- [ ] **Spot / edge clean**, find-robot, reboot.

## Map editing

- [ ] Decode the room/zone write format from the app capture above.
- [ ] Bridge API: rename room, split/merge rooms, edit room outline, add/remove no-go zone, virtual wall, mop-only zone. Snapshot the map (story file + 20002 data) before every write; one-click undo.
- [ ] Home Assistant UI: a map panel/card to draw and edit rooms and zones (in the app's orientation). Evaluate an existing vacuum map card vs. a small custom panel.
- [ ] Per-room settings (suction, water, passes) if the S8 supports them.

## Home Assistant integration

- [x] **`vacuum` entity**: start / pause / resume / return to dock (verified on the S8). Bridge command endpoint `/api/command/<action>`, gated by `S8_ENABLE_COMMANDS`; unverified commands additionally need `S8_ENABLE_UNVERIFIED`.
- [x] Room cleaning via HA's native segments (`vacuum.clean_area` / `async_clean_segments`, `21005 areaClean`), spot/edge clean buttons, fan speed — **built, unverified on the S8** (hidden until `S8_ENABLE_UNVERIFIED=true`).
- [x] Settings as `switch`/`number` entities (carpet boost verified; LED, gentle edges, carpet deep clean/recognition, kitchen-last, hallway-twice, volume unverified).
- [x] Consumable reset buttons (local baseline).
- [x] Cleaning history: rewritten session tracking (pause/resume/return stay one run; stale robot counters not trusted), `sensor.*_last_clean` with recent runs. Today's 3 test runs corrected.
- [x] Renamed `*_active_map` → `*_active_multi_story_map`, `*_saved_floor_count` → `*_saved_map_count`.
- [x] **Scheduling** (stored on the robot): read `21002`, write full list `21001`. Switch per schedule, do-not-disturb switch, `s8_local.add_schedule` / `update_schedule` / `delete_schedule` / `set_do_not_disturb`. Live-tested add/disable/edit/delete on the S8.
- [x] **Sleep handling**: robot goes `dormant` off the charger and ignores commands until woken physically. `binary_sensor.*_asleep`; commands fail immediately with a clear message instead of timing out; sleep notices are not problem alerts.
- [ ] Remote wake: capture what (if anything) the app does to wake a dormant robot.
- [ ] Verify the unverified commands above on the S8 (needs someone present), then flip them to verified.
- [ ] Zone (rectangle) cleaning (`21032`).

## Reliability

- [x] Proxy: reassemble cloud frames and local-control JSON split across 1 KiB reads (large commands like schedules were dropped).

- [ ] **Local control after reboot.** After a reboot the S8 sometimes uses a TLS push endpoint (port 443) that the proxy now passes through untouched, so the robot stays online but local commands can't reach it until it falls back to the plain port-80 channel (today that took a power cycle). Options: terminate that TLS channel in the proxy, or steer `/list/get` so the robot only ever gets port-80 endpoints.
- [ ] **Start/dock latency.** Start and dock take 30–70 s; pause is near-instant. Timestamp proxy forward vs. robot ack to confirm it's robot-side.
- [ ] **Health-based fail-open.** If the proxy dies while proxy-host is up, the robot loses cloud. pfSense gateway-down skip only covers proxy-host being unreachable. Add a health check that drops the policy route (or a watchdog that restarts / bypasses).
- [ ] Long-run soak: cloud socket reconnects, push-key rotation on robot reboot, mitmweb flow memory growth.
- [ ] Stop retaining full mitmweb flows in production (memory + sensitive data); keep only what the handlers need.

## Cloud independence

- [ ] Consumable reset on the robot itself (`/clean/dev/resetmaterial`; valid `material` values unknown, needs app capture).
- [ ] Map files: the proxy already captures/serves story files locally; confirm nothing else in the map flow needs 360's storage.
- [ ] Replace cloud registration (`/clean/dev/register`, push key, `/list/get`) with a local implementation so the robot works with no Internet.
- [ ] Decide on cloud fallback behaviour once fully local (user wants the app to keep working when local fails).

## Packaging / release

- [ ] Home Assistant add-on running the proxy + bridge inside HAOS (on hold per user). Move the pfSense policy route target from proxy-host to the HA host.
- [ ] HACS-installable custom integration (`custom_components/s8_local`), config flow from the UI instead of YAML.
- [ ] Upstream or vendor the cn360-proxy patch set (`proxy-patches/`).
- [ ] CI: run `bridge` unit tests.
- [ ] Publish to GitHub (all commits are local only; re-check for private data before pushing).

## Known caveats

- Error-code meanings come from 360's shared app table (`errorInfo_us.json`), not an S8-specific source.
- Cleaning history starts from when the bridge began running; old cloud history is not imported (by choice).
- The 360 app's "in use" map label can lag after a local map restore.
