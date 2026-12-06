# S8 live test plan (at the robot)

Step-by-step checks for everything built but not yet exercised on a real S8. Run them with
someone standing next to the robot. Each item says what to send, what should happen, and what
to change in the code once it passes.

Placeholders: `<BRIDGE>` = bridge host:port (e.g. `192.0.2.10:8787`), `<TOKEN>` = bridge bearer
token (read it from the token file; never paste it into chat or commit it). `vacuum.s8` /
`button.s8_*` stand for your entity ids (default device name gives `vacuum.360_s8_robot_vacuum`).

```sh
B=http://<BRIDGE>; H="Authorization: Bearer <TOKEN>"
st() { curl -s -H "$H" $B/api/status | python3 -m json.tool | grep -E '"mode"|asleep|last_command|unverified' ; }
ev() { curl -s -H "$H" "$B/api/events?limit=10" | python3 -m json.tool ; }
```

## 0. Before you start

1. Back up the bridge state: `cp $S8_STATE $S8_STATE.pre-live-test` (on the bridge host).
2. Start the bridge with `S8_ENABLE_COMMANDS=true S8_ENABLE_UNVERIFIED=true`; reload the HA
   integration so the unverified entities/features appear.
3. Robot on its saved map: docked, or inside a mapped room. `curl -s -H "$H" $B/api/status` shows
   the expected `active_story`; `GET /api/zones` lists the zones you expect.
4. Keep the 360 app open on a phone to compare, and `ev` running between steps.
5. After each pass, set the flag named in the step and add a line to TODO.md (done separately).
   If a step fails, leave the flag, note what the robot did (event log + app), and move on.

Stop immediately (press the robot's button / `POST /api/command/pause`) if it starts a full
clean you didn't ask for or heads somewhere unexpected. If the map is replaced, restore it with
`s8_local.restore_pinned_map` (robot docked).

## 1. Room clean: `21005 areaClean`

Robot docked. Pick two small adjacent rooms (`curl -s -H "$H" $B/api/rooms`).

- HA: `vacuum.clean_area` (segments) on `vacuum.s8` with the two room ids, **with
  `S8_ROOMS_LOCAL` off** (so HA uses `/api/command/rooms`).
- curl: `curl -s -H "$H" -X POST $B/api/command/rooms -d '{"rooms":[2,5]}'`
- Expect: 202; robot undocks within ~30-70 s and cleans only those rooms; mode `sweep` /
  `areaClean`; app shows a room clean. Pause + dock after one room is enough.
- Pass: `bridge/s8_commands.py` `movement('rooms')` → `verified_on_s8=True`.
- Fail (robot ignores it, or does a full clean): try 1b.

### 1b. Room clean fallback: app's `30000` composite (`21023` + `21005 appointClean`)

Not implemented as a bridge command (no builder yet). Fallback options, in order:
1. Use the rooms-local path (step 13) instead, which is what the app does on the S8.
2. Capture the app's room clean through the proxy (proxy log, local-control stream) and add a
   builder like `s8_zones.clean_areas_command` with the captured `21023` payload.
- Record which path worked in TODO.md; no flag to flip until a builder exists.

## 2. Spot clean / edge clean

Robot idle in an open area of a mapped room (or docked).

- Spot: HA `button.press` on `button.s8_spot_clean` (or `vacuum.clean_spot`);
  curl `curl -s -H "$H" -X POST $B/api/command/spot -d '{}'`
- Edge: HA `button.press` on `button.s8_edge_clean`;
  curl `curl -s -H "$H" -X POST $B/api/command/edge -d '{}'`
- Expect: spot = small spiral (~1.5 m square) around the robot then stops/returns; edge = follows
  walls. Mode in status changes (record the actual `mode` value, e.g. `pointClean`/`edgeClean`).
- Pass: `movement('spot')` / `movement('edge')` → `verified_on_s8=True`. If the mode names differ
  from `ACTIVITY` in `custom_components/s8_local/vacuum.py`, add them there.

## 3. Fan speed / suction (`21022`)

Robot cleaning (start a short run) so the change is audible.

- HA: `vacuum.set_fan_speed` on `vacuum.s8`, `fan_speed: max`, then `quiet`.
- curl: `curl -s -H "$H" -X POST $B/api/setting/suction -d '{"value":"max"}'`
  (values `quiet|standard|strong|max` → sent as `quiet|auto|strong|max`).
- Expect: suction audibly changes; status `windPower` changes (note the number for each value);
  app shows the new level.
- Pass: `settings('suction')` → `verified_on_s8=True` (in `settings()` make `verified_on_s8`
  true for `suction`); fix `SUCTION` names and `WIND_POWER` in `vacuum.py` to match what you saw.

## 4. Settings (`21024`)

Robot docked and awake (not dormant). For each, toggle in HA, check the app (pull to refresh
the settings page), then toggle back.

| HA entity | curl `POST $B/api/setting/<name>` body | expect in app |
|---|---|---|
| `switch.s8_status_led` | `led` `{"value":false}` | LED off / indicator light setting off |
| `switch.s8_gentle_edge_cleaning` | `soft_along_wall` `{"value":true}` | gentle edges on |
| `switch.s8_carpet_deep_clean` | `carpet_depth_clean` `{"value":true}` | carpet deep clean on |
| `switch.s8_carpet_recognition` | `carpet_auto_recognize` `{"value":true}` | carpet recognition on |
| `switch.s8_clean_kitchen_bathroom_last` | `kitchen_last` `{"value":true}` | kitchen/bathroom last on |
| `switch.s8_clean_hallways_twice` | `hallway_double` `{"value":true}` | hallways twice on |
| `number.s8_voice_volume` | `volume` `{"value":3}` | volume 3; the next voice prompt is quieter |
| (none) | `water_level` `{"value":"high"}` | mop water level high (mop fitted) |

- Pass (each): in `bridge/s8_commands.py` `settings()`, mark that name verified (extend the
  `verified_on_s8=(name == 'auto_boost')` check, or pass `verified_on_s8=True` for volume /
  water level); and in `switch.py` `SWITCHES` set the 4th field to `True`.

## 5. Room-specific schedule

Robot docked. Pick a time 3-5 minutes ahead.

- HA: `s8_local.add_schedule` with `time: "HH:MM"`, `days: [<today>]`, `rooms: [2]`,
  `suction: quiet`.
- curl: `curl -s -H "$H" -X POST $B/api/schedule/add -d '{"time":"HH:MM","days":["mon"],"rooms":[2],"suction":"quiet"}'`
- Expect: 200 with the new entry; `GET $B/api/schedule?refresh=1` shows it with the rooms; the
  app lists it with that room. At the time, the robot cleans only room 2, quietly.
  Also confirms weekday numbering (0 = Sunday): it must fire on the day you picked.
- Cleanup: `s8_local.delete_schedule` with its number.
- Pass: no code flag; tick "Schedule with rooms / suction" and the weekday caveat in TODO.md.

## 6. Find robot (`21020 ctrlCode 3010`)

Robot docked or idle, awake.

- HA: `button.press` on `button.s8_find_robot`.
- curl: `curl -s -H "$H" -X POST $B/api/command/find -d '{}'`
- Expect: the robot plays its "I'm here" sound; it does not move.
- Pass: `movement('find')` → `verified_on_s8=True`. Also try while dormant with auto-wake off
  (expected: 409 asleep); if the S8 answers 21020 while dormant, add `'21020'` to
  `WORKS_ASLEEP` in `bridge/s8_bridge.py`.

## 7. Restart robot (`21024 {"cmd":"reboot"}`)

Robot **docked** (it must come back on the dock). Expect local control to drop until the robot
reconnects; see TODO "Local control after reboot" — it may come back on the TLS channel and stay
unreachable locally until a power cycle. Only run this when you can power-cycle it.

- HA: `button.press` on `button.s8_restart_robot` (under the device's Configuration section).
- curl: `curl -s -H "$H" -X POST $B/api/command/reboot -d '{"delay_ms":0}'`
- Expect: robot restarts (boot chime) within a few seconds (or after `delay_ms`); bridge shows
  `robot_connected: false` then `true` again; the active map is unchanged.
- Pass: `movement('reboot')` → `verified_on_s8=True`.

## 8. Auto-wake movement: `S8_WAKE_METHOD=start_pause` (default)

Robot dormant: leave it idle off the dock inside a mapped room until status `mode` is `dormant`
(`st`). Mark its position on the floor (tape).

- HA: turn on `switch.s8_auto_wake`, then toggle `switch.s8_carpet_boost`.
- curl: `curl -s -H "$H" -X POST $B/api/setting/auto_boost -d '{"value":true,"auto_wake":true}'`
- Expect: 202 after ~20-35 s, `woke_robot_s` in the reply; events show `auto-wake (start_pause)`;
  bridge log shows `ack True` (pause went out on the start ack). The robot should not leave the
  tape mark by more than a few cm; mode ends `pause` and the setting is applied.
- Record: distance moved, `woke_robot_s`, and whether the log said `ack True` or `ack False`.
- Pass: tick "Auto-wake movement" in TODO.md; note the distance in README Safety.

## 9. Auto-wake movement: `S8_WAKE_METHOD=dock_stop`

Same setup, bridge restarted with `S8_WAKE_METHOD=dock_stop`.

- Same HA/curl call as step 8.
- Expect: events show `auto-wake (dock_stop)`; robot wakes, at most turns towards the dock, then
  stops (`21012 stop`); mode `idle`/`pause`; setting applied.
- Watch for: robot continuing to the dock (stop ignored) — the bridge re-sends the stop once
  after ~5 s; if it still docks, dock_stop is not usable. Also note if `21012 stop` (stop
  charging) is acked at all.
- Pass: if it moves less than start_pause, make `dock_stop` the default (`WAKE_METHOD` in
  `bridge/s8_bridge.py`, README table); also mark `movement('stop_charging')` verified.

## 10. Schedule write while dormant (`S8_SCHEDULE_WRITE_DORMANT=true`)

Robot dormant (as in step 8), auto-wake switch **off**, bridge with
`S8_SCHEDULE_WRITE_DORMANT=true`.

- HA: `s8_local.add_schedule` with `at:` a one-off time tomorrow.
- curl: `curl -s -H "$H" -X POST $B/api/schedule/add -d '{"at":<unix ts tomorrow>}'`
- Expect, either:
  - 200, events show `schedule written while dormant`, robot did **not** move and is still
    `dormant`; the app shows the new schedule → **pass**.
  - 409 asleep, events show `dormant schedule write failed: …` → robot ignores writes while
    dormant (fallback works). Repeat with auto-wake on: expect wake + 200.
- Pass: make `S8_SCHEDULE_WRITE_DORMANT` default true (or add `'21001'` to `WORKS_ASLEEP` and
  drop the flag); tick the TODO item. Delete the test schedule afterwards.

## 11. Zone writes while asleep

Robot dormant, auto-wake off.

- HA: `s8_local.add_zone` with `type: no_go`, `rect: [x1, y1, x2, y2]` (a small box in a corner).
- curl: `curl -s -H "$H" -X POST $B/api/zones/add -d '{"type":"no_go","rect":[0,0,500,500]}'`
- Expect: 409 asleep, fast, no snapshot created. Then with auto-wake on (switch, or add
  `"auto_wake":true`): robot wakes (step 8 behaviour), 200, zone appears in the app and in the
  next map push. Undo with `s8_local.undo_zone_change`.
- Extra (to learn whether the gate is needed): temporarily add `'30000'` to `WORKS_ASLEEP`,
  restart, repeat without auto-wake: if the robot acks and the zone appears after it wakes, zone
  writes work while dormant → keep `'30000'` in `WORKS_ASLEEP`. Otherwise revert.

## 12. Zone clean (`/api/clean_areas`, `21023 extraAreas` + `21005 reAppointClean`)

Robot docked. Pick a 1-2 m box in an open area (coordinates from the map card's draw tool).

- HA: `s8_local.clean_area` with `rects: [[x1, y1, x2, y2]]`, or draw a box on the map card.
- curl: `curl -s -H "$H" -X POST $B/api/clean_areas -d '{"rects":[[x1,y1,x2,y2]]}'`
- Expect: 202 `{"started":true}`; robot cleans only inside the box, then docks; the box does not
  stay as a zone in `GET /api/zones`.
- While dormant (no auto-wake): the start inside the composite should wake it — robot wakes,
  cleans the box (check it doesn't do a full clean). With auto-wake on: woken first, then sent.
- Pass: tick "Zone cleaning" in TODO.md (it is not `21032`); if dormant zone clean does a full
  clean instead, always wake first (send with `auto_wake`) and note it in README.

## 13. Rooms (local): `26100 areaModify` / `26100 start`

Bridge with `S8_ROOMS_LOCAL=true` (+ commands + unverified), proxy `AreaSetting.py` loaded.
First open the room settings in the 360 app and save once, so the bridge has 360's copy
(`GET $B/api/rooms/settings` shows a non-null `baseline` and `cloud_copy_at`).

- Rename: HA `s8_local.rename_room` `room: 2`, `name: Test room`;
  curl `curl -s -H "$H" -X POST $B/api/rooms/2 -d '{"name":"Test room"}'`
  Expect: 200; proxy log shows the robot fetching `getAreaSetting` and the bridge answering;
  next map push / `GET $B/api/rooms` shows the new name.
- Per-room: `s8_local.set_room` `room: 2`, `suction: quiet`, `water: 1`, `passes: 2` → 200; app
  room settings show the change after its next fetch.
- Room clean: `vacuum.clean_area` / map card room clean (now via `/api/rooms/clean`);
  curl `curl -s -H "$H" -X POST $B/api/rooms/clean -d '{"rooms":[2]}'`
  Expect: robot cleans only room 2 with those settings.
- Undo: `s8_local.undo_room_change` → names/settings back.
- Pass: `ROOMS_VERIFIED = {'areaModify': True, 'start': True}` in `bridge/s8_bridge.py` (each
  independently); README "Rooms (local)" drop *unverified*.

## After the session

- Restart the bridge without `S8_ENABLE_UNVERIFIED` (unless you want it on) and with the chosen
  `S8_WAKE_METHOD` / `S8_SCHEDULE_WRITE_DORMANT`.
- Commit the flag flips with a note of what was observed (no tokens, IPs or serials).
