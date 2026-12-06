# AGENTS.md

Guide for anyone (human or agent) changing this repo. Read `README.md` for features and `TODO.md` for status first.

## Layout

- `bridge/`: Python 3.11+ HTTP service (stdlib + Pillow, SQLite). Decodes robot status/map pushes, keeps maps, history, alerts, events, zones, rooms and schedules, and sends commands through the proxy's local-control port (4468).
  - `s8_bridge.py` HTTP API + state; `s8_commands.py` command builders (`Command(..., verified_on_s8)`); `s8_local.py` map decode/render; `s8_zones.py`, `s8_rooms.py`, `s8_schedule.py`, `s8_path.py`, `s8_latency.py`.
- `custom_components/s8_local/`: Home Assistant integration (talks only to the bridge, default port 8787) and `www/s8-map-card.js` (Lovelace card) with node tests `www/card_*_test.js`.
- `proxy-patches/`: patch set for upstream [cavefire/cn360-proxy](https://github.com/cavefire/cn360-proxy) at the pinned commit in `scripts/apply-proxy-patches.sh`. `cn360-proxy-s8.patch` plus addon modules (`StoryFiles`, `AreaSetting`, `PushSteering`, `LocalCloud`). `scripts/s8_addons.py` loads any addon not already wired in `HttpHandler.py`.
- `deploy/`: health check, watchdog, compose overrides, mitmdump start script. See `docs/OPERATIONS.md`.
- `addon/s8_local/` + `repository.yaml`: Home Assistant add-on (proxy + bridge).
- `docs/`: `LIVE_TEST_PLAN.md` (at-robot checklist), `OPERATIONS.md`, `CLOUD_INDEPENDENCE.md`, `PUBLISH_AUDIT.md`.

## Tests

- Run `./run_tests.sh` before every commit; it must end with `ALL-TESTS-RAN` and no failures. CI runs the same script.
- New logic gets unit tests next to it (`bridge/test_*.py`, `proxy-patches/test_*.py`, `deploy/test_*.py`, `www/card_*_test.js`); add new suites to `run_tests.sh` if discovery doesn't pick them up.
- Use fake robots/proxies and placeholder data in tests (synthetic serials, map ids like `1600000100`, documentation IPs like `192.0.2.x`).
- After changing `cn360-proxy-s8.patch`, regenerate it from a patched upstream clone and check it applies cleanly to the pinned commit (`scripts/apply-proxy-patches.sh <dir>`).

## Feature gating

- Commands are off unless `S8_ENABLE_COMMANDS=true`.
- Anything not exercised on a real S8 has `verified_on_s8=False` and is hidden/refused unless `S8_ENABLE_UNVERIFIED=true`. Only flip `verified_on_s8=True` after a live test (record it in `TODO.md`).
- Other flags default to the safe/old behaviour: `S8_ROOMS_LOCAL`, `S8_ENABLE_MAP_RESTORE`, `S8_AUTO_RESTORE_PINNED`, `S8_SCHEDULE_WRITE_DORMANT`, `S8_WAKE_METHOD`, `S8_CLOUD_MODE` (default `off`), `S8_FORCE_PLAIN_PUSH` (default on). New behaviour that changes what the robot or the cloud sees goes behind a flag.

## Safety rules

- Never send a movement or write command to the robot (start, dock, wake, zone/room/schedule/settings writes, map restore, reboot) unless the user is present and asked for it. Reads are fine.
- Keep map safety: start / zone clean / auto-wake are refused unless the robot is docked or inside a room of its saved map; don't weaken this without the user.
- Snapshot before every zone/room write and keep undo working.
- Don't change the live deployment (proxy host, Home Assistant, router/firewall) without the user. Prepare changes in the repo; deployment is a separate, explicit step.
- Never contact 360's cloud from tooling or tests.

## Private data

The repo is meant to be published. Never commit: robot serials, push keys, bridge tokens, account data, real map ids (`cleanId` timestamps), LAN addresses, host names, the robot's personal name, or captures. Use placeholders. Keep scratch secrets out of the repo and delete them when done. See `docs/PUBLISH_AUDIT.md`.

## Workflow conventions

- Small, focused commits; one feature per branch. Parallel work uses separate git worktrees off `main`, merged back with `--no-ff`; remove the worktrees afterwards.
- `TODO.md`: keep sections and priority order; tick items only when verified (say "code done, live-test pending" otherwise); move findings into the item, not into separate notes.
- Append to `README.md` sections rather than rewriting them; document every new env var there.
- Don't push to GitHub until the publish audit is resolved and the user approves.
