# 360 S8 Local integration (`s8_local`)

The **360 S8 Local** integration connects Home Assistant to a **360 Smart S8** robot vacuum
from [360 (Qihoo 360)](https://www.360.cn/) without depending on the 360 cloud for status,
maps or commands. 360 makes robot vacuums that are normally controlled through the 360
Robot app and 360's cloud; this integration gives you the robot's state, maps, schedules,
restricted zones, consumables and alerts as Home Assistant entities and actions, kept on
your own network.

- Project and issue tracker: <https://github.com/drwahl/360-Smart-Robot-Hassio>
- Add-on documentation: [`addon/s8_local/DOCS.md`](../addon/s8_local/DOCS.md)
- Router setup: [`docs/ROUTING.md`](ROUTING.md); running the bridge outside Home Assistant: [`docs/OPERATIONS.md`](OPERATIONS.md)

Contents: [How it works](#how-it-works) · [Supported devices](#supported-devices) ·
[Installation](#installation) · [Installation parameters](#installation-parameters) ·
[Configuration parameters](#configuration-parameters) · [Data updates](#data-updates) ·
[Supported functionality](#supported-functionality) · [Actions](#actions) ·
[Examples](#examples) · [Use cases](#use-cases) · [Known limitations](#known-limitations) ·
[Troubleshooting](#troubleshooting) · [Removing the integration](#removing-the-integration)

## How it works

```
robot ──(TCP 80/443, routed by your router)──► 360 S8 Local add-on ──► 360 cloud
                                                 │  patched cn360-proxy
                                                 │  S8 bridge (HTTP API, port 8787)
                                                 ▼
                                        360 S8 Local integration (this)
```

1. **Robot → proxy.** Your router sends the robot's web traffic (TCP 80/443) to the Home
   Assistant host, where the add-on's patched [cn360-proxy](https://github.com/cavefire/cn360-proxy)
   receives it. The proxy still relays traffic to 360's cloud, so the 360 app keeps working.
2. **Proxy → bridge.** The **S8 bridge** (in the same add-on) reads the robot's status and
   map pushes from the proxy's local control port, decodes them, keeps maps, history, alerts,
   events, zones, rooms and schedules in a local database, and sends commands back to the
   robot through the proxy.
3. **Bridge → integration.** The integration talks only to the bridge's HTTP API (bearer
   token, default port 8787). It never contacts 360's cloud.

## Supported devices

Requires **Home Assistant 2026.10 or newer** (the integration uses the `probatio` schema library shipped since 2026.10).

Known to work:

- **360 Smart S8** robot vacuum (360 product id `60008`). Every feature not marked
  *unverified* below was tested on a real S8.

Untested / not supported:

- Other 360 robots (S5, S6, S7, S9, X-series, …). They may use similar protocols, but
  nothing has been tested on them; commands and the map format may differ. Reports are
  welcome in the [issue tracker](https://github.com/drwahl/360-Smart-Robot-Hassio/issues).
- Robots from other brands (the bridge speaks only 360's protocol).
- More than one robot per bridge (one bridge = one robot = one config entry).

## Installation

### Prerequisites

1. A 360 S8 that is already set up in the 360 app and on your Wi-Fi. Give it a fixed
   address (DHCP reservation) on your router.
2. A router that can route the robot's TCP 80/443 traffic to the Home Assistant host
   (source-based policy routing). Recipes for pfSense, OPNsense, OpenWrt, MikroTik, UniFi
   and Linux routers are in [`docs/ROUTING.md`](ROUTING.md).
3. Home Assistant OS or Supervised for the add-on (recommended). With Home Assistant
   Container/Core, run the proxy and bridge yourself ([`README.md`](../README.md#setup),
   [`docs/OPERATIONS.md`](OPERATIONS.md)).

### With the add-on (recommended, discovered automatically)

1. **Add the add-on repository**: *Settings → Add-ons → Add-on store → ⋮ → Repositories*,
   add `https://github.com/drwahl/360-Smart-Robot-Hassio`, install **360 S8 Local**.
2. **Install the integration** with HACS / the Marketplace: *HACS → ⋮ → Custom repositories*,
   add the same URL as type *Integration*, install **360 S8 Local**, restart Home Assistant.
3. **Configure the add-on**: set `robot_ip` to the robot's address and start it. The log
   shows `iptables redirect for <ROBOT_IP> -> :<PROXY_PORT>`.
4. **Add the integration**: the add-on announces the bridge through Supervisor discovery.
   Go to *Settings → Devices & services*, select **Add** (or **Configure**) on the
   discovered *360 S8 Local* and confirm. Host, port and token are filled in from the add-on.
5. **Route the robot** to the Home Assistant host at your router
   ([`docs/ROUTING.md`](ROUTING.md)), then power-cycle the robot or reset its router states.
6. Check that the *Robot connected* sensor turns `True`.

### Manual setup (bridge outside the add-on, or without discovery)

1. Install the integration (HACS / Marketplace as above, or copy
   `custom_components/s8_local` to `/config/custom_components/`) and restart Home Assistant.
2. Go to *Settings → Devices & services → Add integration* and search for **360 S8 Local**.
3. Enter the [installation parameters](#installation-parameters) and select **Submit**. The
   integration checks that the bridge answers with that token before it creates the entry.

The old `s8_local:` block in `configuration.yaml` is deprecated: it is only imported when no
entry exists yet and is ignored otherwise (see [Troubleshooting](#troubleshooting)).

## Installation parameters

| Parameter | Required | Description |
|---|---|---|
| **Host** | yes | IP address or host name of the bridge. With the add-on this is `127.0.0.1` (Home Assistant Core and the add-on share the host network). For a separately run bridge, the address of that host (`S8_BIND`). |
| **Port** | yes (default `8787`) | Bridge API port: the add-on option `bridge_port`, or `S8_PORT` for a separately run bridge. |
| **Token** | yes | Bearer token of the bridge. Add-on: the `bridge_token` option, or, if that is empty, the generated token in the add-on's `/data/bridge/token` (set `bridge_token` if you need to type it). Separately run bridge: the content of the file named by `S8_TOKEN_FILE`. |

With add-on discovery you are only asked to confirm; the add-on supplies all three. If the
add-on's port or token changes, discovery updates the existing entry and reloads it.

## Configuration parameters

The integration has no options dialog. Settings you can change after setup:

| Setting | Where | Description |
|---|---|---|
| **Auto-wake** | `switch.360_s8_robot_vacuum_auto_wake` (stored in the entry's options) | Off by default. When on, a dormant robot is woken (start, then pause; it may move briefly) before settings, schedule, room or zone writes and zone clean, instead of failing with "robot is asleep". |
| **Host / Port / Token** | *Settings → Devices & services → 360 S8 Local → ⋮ → **Reconfigure*** | Point the entry at a moved bridge or a new token without removing it. Same meaning as the [installation parameters](#installation-parameters). |
| **Token only** | Re-authentication prompt | When the bridge rejects the stored token, Home Assistant shows *Bridge token changed*; enter the current token. Restarting the add-on also re-sends it. |

Which features are available is decided by the bridge (add-on options, see
[`addon/s8_local/DOCS.md`](../addon/s8_local/DOCS.md#options)):

| Add-on option (bridge variable) | Default | Effect in Home Assistant |
|---|---|---|
| `enable_commands` (`S8_ENABLE_COMMANDS`) | on | Vacuum controls, schedules, zones and settings. Off = read-only: the vacuum entity and command entities are unavailable. |
| `enable_unverified` (`S8_ENABLE_UNVERIFIED`) | off | Makes the *unverified* entities and vacuum features available (see [Supported functionality](#supported-functionality)). |
| `enable_map_restore` (`S8_ENABLE_MAP_RESTORE`) | on | *Multi-story map* select and `s8_local.restore_pinned_map`. |
| `rooms_local` (`S8_ROOMS_LOCAL`) | off | Room rename / per-room settings actions and the room-clean path (experimental, also needs `enable_unverified`). |

## Data updates

- **Push (alerts):** the integration keeps a long-poll open to the bridge
  (`/api/alerts/wait`, 50 s per request). Robot faults and notices arrive within about a
  second; each one fires an `s8_local_alert` event, problems also create a persistent
  notification, and the entities are refreshed immediately.
- **Polling (status):** status, battery, mode, consumables, maps, saved maps, history,
  events, restricted zones and room settings are read from the bridge every **15 seconds**.
  These are local HTTP requests to the bridge only; the robot is not queried.
- **Polling (schedules):** robot schedules and do-not-disturb are read every **5 minutes**,
  because each read is a round-trip to the robot. After a change from Home Assistant the
  new schedule list is applied at once. If the robot is asleep or the bridge just
  restarted, the last known schedules are kept.
- **Map image:** the *Map* camera fetches the rendered PNG from the bridge when it is viewed.
- **Bridge side:** the robot pushes its status and map to the bridge as they change; when
  the robot is quiet the bridge also polls it (`status_poll`, default 120 s) and polls the
  cleaning path while it cleans (`path_poll`, default 4 s).
- After an action, the integration requests a refresh, so the result usually shows within
  a few seconds.

## Supported functionality

All entities belong to one device, *360 S8 robot vacuum* (rename it on the device page).
Entity ids below are the defaults for that name (names come from the integration's
translations; a fresh install always gets these ids, an existing install keeps the ids it
already has). **Category**: *config* and *diagnostic* entities appear in those sections of
the device page and are left out of auto-generated dashboards. **Enabled** = enabled by
default on a new install; disabled ones can be enabled on the entity's settings page
(existing installs keep their current enabled state).
Entities marked *unverified* are always created but stay **unavailable** unless the add-on
runs with `enable_unverified` (`S8_ENABLE_UNVERIFIED=true`); the generated dashboard shows
them only while they are available. Command entities are unavailable when commands are off
(`enable_commands`).

### Vacuum

| Entity | Description | Category | Enabled |
|---|---|---|---|
| **360 S8 robot vacuum** (`vacuum.360_s8_robot_vacuum`) | State (cleaning, paused, returning, docked, idle, error), battery, fan speed. Start (resumes a paused run), pause, stop (= pause, the S8 has no separate stop), return to dock, `vacuum.send_command`. Unavailable while the robot is not connected to the bridge or commands are off. *Unverified:* fan speed (`quiet`, `standard`, `strong`, `max`), spot clean, room cleaning (`vacuum.clean_area` / segments). | – | yes |

### Camera

| Entity | Description | Category | Enabled |
|---|---|---|---|
| **Map** (`camera.360_s8_robot_vacuum_map`) | The robot's current map (rooms, zones, dock) rendered by the bridge. | – | yes |

### Sensors

| Entity | Description | Category | Enabled |
|---|---|---|---|
| **Battery** (`_battery`) | Battery level (%, device class battery). | – | yes |
| **Mode** (`_mode`) | Raw robot mode (`sweep`, `pause`, `backcharge`, `charge`, `fullcharge`, `idle`, `dormant`, …). | diagnostic | yes |
| **Suction** (`_suction`) | Suction level reported by the robot (0–3; the vacuum's fan speed shows it by name). | diagnostic | no |
| **Water level** (`_water_level`) | Mop water level reported by the robot. | diagnostic | no |
| **Current clean time** (`_current_clean_time`) | Duration of the current/last run as reported by the robot (device class duration; shown in minutes). | – | yes |
| **Current clean area** (`_current_clean_area`) | Area of the current/last run as reported by the robot (m²). | – | yes |
| **Error state** (`_error_state`) | Robot error state code (0 = none). | diagnostic | yes |
| **Active multi-story map** (`_active_multi_story_map`) | Name of the saved map in use. | – | yes |
| **Saved map count** (`_saved_map_count`) | Number of visible saved maps (the *Multi-story map* select lists them). | diagnostic | no |
| **Robot connected** (`_robot_connected`) | `True` while the robot is connected to the local proxy/bridge. | diagnostic | yes |
| **Filter remaining**, **Mainbrush remaining**, **Sidebrush remaining**, **Sensor remaining** (`_filter_remaining`, `_mainbrush_remaining`, `_sidebrush_remaining`, `_sensor_remaining`) | Consumable life left (%); attributes `robot_consumed`, `total`, `local_reset_baseline`. | – | yes |
| **Last clean** (`_last_clean`) | Start time of the most recent run (timestamp); attributes `in_progress`, `recent_runs` (mode, area, duration). | – | yes |
| **Restricted zones** (`_restricted_zones`) | Number of no-go / mop-only zones and virtual walls; attributes `zones` (with ids for `s8_local.delete_zone`) and `undo_snapshots`. | diagnostic | yes |
| **Last event** (`_last_event`) | Latest event (mode/map change, notice, command and its source); the last 25 in the `events` attribute. | diagnostic | yes |

### Binary sensors

| Entity | Description | Category | Enabled |
|---|---|---|---|
| **Problem** (`_problem`) | On while the robot reports an active fault or is lost; attributes `alerts`, `categories`, `codes`. | – | yes |
| **Asleep** (`_asleep`) | On while the robot is dormant (ignores settings until woken by start/dock or auto-wake). | – | yes |

### Select

| Entity | Description | Category | Enabled |
|---|---|---|---|
| **Multi-story map** (`_multi_story_map`) | Switch the robot to another saved map (robot must be docked; needs `enable_map_restore`). Pinned home maps are listed first and marked 📌. | – | yes |

### Switches

| Entity | Description | Category | Enabled |
|---|---|---|---|
| **Carpet boost** (`_carpet_boost`) | Raise suction on carpet. | config | yes |
| **Auto-wake** (`_auto_wake`) | Wake a dormant robot before writes (see [Configuration parameters](#configuration-parameters)). | config | yes |
| **Schedule HH:MM days** (one per robot schedule) | Enable/disable that cleaning schedule; attributes include `number` (for the schedule actions), rooms, suction. Added/removed as schedules appear/disappear on the robot. | config | yes |
| **Do not disturb HH:MM–HH:MM** | Enable/disable the robot's do-not-disturb window. | config | yes |
| *Unverified:* **Status LED**, **Gentle edge cleaning**, **Carpet deep clean**, **Carpet recognition**, **Clean kitchen/bathroom last**, **Clean hallways twice** | Robot settings. The last four are assumed-state (the S8 doesn't report them). | config | yes |

### Number

| Entity | Description | Category | Enabled |
|---|---|---|---|
| *Unverified:* **Voice volume** (`_voice_volume`) | Voice prompt volume, 0–10. | config | yes |

### Buttons

| Entity | Description | Category | Enabled |
|---|---|---|---|
| **Reset filter / main brush / side brush / sensors counter** | Reset the consumable's remaining % after replacing the part (bridge baseline only, see [Known limitations](#known-limitations)). | config | yes |
| *Unverified:* **Edge clean**, **Spot clean**, **Find robot** | Start an edge clean / spot clean; make the robot play a sound. | – | yes |
| *Unverified:* **Restart robot** | Reboot the robot (device class restart). | config | yes |

### Events

- `s8_local_alert`: fired for every robot fault or notice, with `source`, `code`,
  `category` (`stuck`, `brush`, `dustbin`, `sensor`, `lost`, `battery`, `other`, …),
  `message`, `raised_at`, `restore_target`.

### Dashboard and map card

- **Dashboard strategy** `custom:s8-local` (Home Assistant 2026.5+): *Settings → Dashboards →
  Add dashboard → Community dashboards → 360 S8 robot vacuum*. See [Examples](#dashboard).
- **Map card** `custom:s8-map-card`: interactive map with rooms, zones, live path; draw and
  delete zones, zone clean, room selection. Registered automatically.

## Actions

Every action accepts an optional `config_entry_id` (**Robot**): the 360 S8 config entry to
use. It is only needed when more than one 360 S8 entry is set up; otherwise the only loaded
entry is used. Actions that write to the robot need commands enabled on the bridge; a
refused or failed request is shown as an error.

### Action: Add schedule (`s8_local.add_schedule`)

Adds a cleaning schedule on the robot. Give `time` (+ `days`) for a repeating schedule, or
`at` for a one-off.

| Data attribute | Optional | Description |
|---|---|---|
| `time` | yes* | Start time of a repeating schedule (`HH:MM`). |
| `days` | yes | Weekdays (`sun` … `sat`); default every day. |
| `at` | yes* | Date and time of a one-off schedule (future). |
| `rooms` | yes | Room ids to clean; empty = whole home. |
| `suction` | yes | `quiet`, `auto`, `strong` or `max`. |
| `water` | yes | Mop water level 0–3 (0 = off). |
| `passes` | yes | 1 or 2. |
| `enabled` | yes | Whether the schedule is on (default `true`). |

\* Exactly one of `time` and `at` is required.

```yaml
action: s8_local.add_schedule
data:
  time: "09:30"
  days: [mon, wed, fri]
  suction: strong
```

### Action: Update schedule (`s8_local.update_schedule`)

Changes a schedule. `schedule` is the number shown in Home Assistant (the schedule switch's
`number` attribute; 1 = first). Other fields as in *Add schedule*; only given fields change.

| Data attribute | Optional | Description |
|---|---|---|
| `schedule` | no | Schedule number (1 = first). |
| `time`, `days`, `at`, `rooms`, `suction`, `water`, `passes`, `enabled` | yes | As for *Add schedule*. |

```yaml
action: s8_local.update_schedule
data:
  schedule: 1
  time: "10:00"
  enabled: true
```

### Action: Delete schedule (`s8_local.delete_schedule`)

| Data attribute | Optional | Description |
|---|---|---|
| `schedule` | no | Schedule number (1 = first). |

```yaml
action: s8_local.delete_schedule
data:
  schedule: 2
```

### Action: Set do-not-disturb (`s8_local.set_do_not_disturb`)

| Data attribute | Optional | Description |
|---|---|---|
| `start` | yes | Start of the quiet period (`HH:MM`). |
| `end` | yes | End of the quiet period (`HH:MM`). |
| `enabled` | yes | Whether do-not-disturb is on. |

```yaml
action: s8_local.set_do_not_disturb
data:
  start: "22:00"
  end: "07:00"
  enabled: true
```

### Action: Add restricted zone (`s8_local.add_zone`)

Adds a no-go zone, mop-only no-go zone or virtual wall on the active map. Coordinates are
millimetres in the robot's map frame (the map card's zone mode draws them for you). The
previous zone list is saved for undo.

| Data attribute | Optional | Description |
|---|---|---|
| `type` | no | `no_go`, `no_mop` or `wall`. |
| `rect` | yes* | `[x1, y1, x2, y2]`, two opposite corners (zones). |
| `points` | yes* | Wall: two points `[[x1, y1], [x2, y2]]`; zone: four corners. |

\* Give either `rect` or `points`.

```yaml
action: s8_local.add_zone
data:
  type: no_go
  rect: [-2675, 3808, -675, 5808]
```

### Action: Delete restricted zone (`s8_local.delete_zone`)

| Data attribute | Optional | Description |
|---|---|---|
| `zone_id` | no | Id from the *Restricted zones* sensor's `zones` attribute. |

```yaml
action: s8_local.delete_zone
data:
  zone_id: 3
```

### Action: Undo zone change (`s8_local.undo_zone_change`)

Restores the zone list from before the last change made from Home Assistant.

| Data attribute | Optional | Description |
|---|---|---|
| `snapshot` | yes | Snapshot id (`undo_snapshots` attribute); empty = most recent. |

```yaml
action: s8_local.undo_zone_change
```

### Action: Zone clean (`s8_local.clean_area`)

Cleans only inside up to five boxes on the active map. Starts the robot (refused unless the
robot is docked or on its saved map).

| Data attribute | Optional | Description |
|---|---|---|
| `rects` | no | List of `[x1, y1, x2, y2]` boxes in robot millimetres (1–5). |

```yaml
action: s8_local.clean_area
data:
  rects:
    - [-5482, -240, -3482, 1759]
```

### Action: Rename saved map (`s8_local.rename_map`)

Names a saved (multi-story) map. Names are kept by the bridge and do not sync to the 360 app.

| Data attribute | Optional | Description |
|---|---|---|
| `map` | yes | Current name or id; empty = map in use. |
| `name` | no | New name (1–64 characters). |

```yaml
action: s8_local.rename_map
data:
  name: Downstairs
```

### Action: Pin home map (`s8_local.pin_map`)

Marks a saved map as the home map for its floor (listed first; named in map-replaced/lost
alerts). Bridge metadata only.

| Data attribute | Optional | Description |
|---|---|---|
| `map` | yes | Name or id; empty = map in use. |
| `unpin` | yes | `true` removes the pin (default `false`). |

```yaml
action: s8_local.pin_map
data:
  map: Downstairs
```

### Action: Hide saved map (`s8_local.hide_map`)

Hides a stale or throwaway map from the *Multi-story map* list (or shows it again). Bridge
metadata only; nothing is deleted.

| Data attribute | Optional | Description |
|---|---|---|
| `map` | no | Name or id of the map. |
| `unhide` | yes | `true` shows it again (default `false`). |

```yaml
action: s8_local.hide_map
data:
  map: Map 2026-12-04
```

### Action: Restore pinned map (`s8_local.restore_pinned_map`)

Switches the robot back to the pinned home map after it replaced or lost its map. The robot
must be docked and map restore enabled.

| Data attribute | Optional | Description |
|---|---|---|
| `map` | yes | Which pinned map if several are pinned; empty = the one last used. |

```yaml
action: s8_local.restore_pinned_map
```

### Action: Rename room (`s8_local.rename_room`) — experimental

Renames a room on the active map without the 360 app. Needs `rooms_local` and
`enable_unverified` on the add-on. Previous settings are saved for undo.

| Data attribute | Optional | Description |
|---|---|---|
| `room` | no | Room id or current name. |
| `name` | no | New name (1–24 characters). |

```yaml
action: s8_local.rename_room
data:
  room: 3
  name: Office
```

### Action: Set room cleaning settings (`s8_local.set_room`) — experimental

Per-room suction, mop water and passes (same requirements as *Rename room*). Give at least
one setting.

| Data attribute | Optional | Description |
|---|---|---|
| `room` | no | Room id or current name. |
| `suction` | yes | `quiet`, `auto`, `strong` or `max`. |
| `water` | yes | 0–3. |
| `passes` | yes | 1 or 2. |

```yaml
action: s8_local.set_room
data:
  room: Office
  suction: max
  passes: 2
```

### Action: Undo room change (`s8_local.undo_room_change`) — experimental

| Data attribute | Optional | Description |
|---|---|---|
| `snapshot` | yes | Snapshot id; empty = most recent. |

```yaml
action: s8_local.undo_room_change
```

### Standard vacuum actions

`vacuum.start`, `vacuum.pause`, `vacuum.stop`, `vacuum.return_to_base` and
`vacuum.send_command` work on the vacuum entity. `vacuum.send_command` takes a bridge
command (`start`, `pause`, `resume`, `dock`, and the unverified `edge`, `spot`, `find`,
`reboot`) or `setting:<name>` with `params: {value: …}`. Start, zone clean and auto-wake are
refused unless the robot is docked or inside a room of its saved map; `params: {force: true}`
overrides this (only when you know the robot can localise).

```yaml
action: vacuum.send_command
target:
  entity_id: vacuum.360_s8_robot_vacuum
data:
  command: dock
```

The integration provides no device triggers or conditions.

## Examples

### Blueprints

Import with a badge, then create an automation under *Settings → Automations & scenes →
Blueprints*.

- **Notify on a robot problem** — error state and last event in the message.
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fnotify_problem.yaml)
- **Consumable running low** — filter / brushes / sensors below a threshold, once a day.
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fconsumable_low.yaml)
- **Clean when everyone leaves** — only when docked with enough battery, in a time window.
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fclean_when_away.yaml)
- **Robot disconnected from the local proxy** — *Robot connected* not `True` for N minutes.
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Frobot_disconnected.yaml)
- **Cleaning finished** — back on the dock, with area and time of the run.
  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdrwahl%2F360-Smart-Robot-Hassio%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fs8_local%2Fcleaning_finished.yaml)

### Notify when the robot is stuck

```yaml
alias: Robot vacuum stuck
triggers:
  - trigger: event
    event_type: s8_local_alert
    event_data:
      category: stuck
actions:
  - action: notify.notify
    data:
      title: Robot vacuum
      message: "{{ trigger.event.data.message }}"
```

### Send the robot home when the alarm is armed for the night

```yaml
alias: Robot vacuum home at night
triggers:
  - trigger: state
    entity_id: alarm_control_panel.home
    to: armed_night
conditions:
  - condition: state
    entity_id: vacuum.360_s8_robot_vacuum
    state: [cleaning, paused]
actions:
  - action: vacuum.return_to_base
    target:
      entity_id: vacuum.360_s8_robot_vacuum
```

### Clean the kitchen area after dinner on weekdays

```yaml
alias: Kitchen zone clean after dinner
triggers:
  - trigger: time
    at: "20:00:00"
conditions:
  - condition: time
    weekday: [mon, tue, wed, thu, fri]
  - condition: state
    entity_id: vacuum.360_s8_robot_vacuum
    state: docked
actions:
  - action: s8_local.clean_area
    data:
      rects:
        - [-5482, -240, -3482, 1759]   # draw it with the map card's "Clean area" mode
```

### Dashboard

- *Settings → Dashboards → Add dashboard → Community dashboards → 360 S8 robot vacuum*
  (Home Assistant 2026.5+), or in YAML:

  ```yaml
  strategy:
    type: custom:s8-local
  ```

- To customise: open it, ⋮ → *Edit dashboard* → **Take control**.
- Older Home Assistant: [`docs/dashboard.yaml`](dashboard.yaml) (replace the placeholder
  entity ids). The map card alone: `type: custom:s8-map-card`.

## Use cases

- **Keep using the 360 app, but automate locally.** Status, maps and commands work over
  your LAN with low latency; the app keeps working through the proxy.
- **Clean while nobody is home** and get a summary when the robot is back on the dock.
- **Get told immediately** when the robot is stuck, its bin or brush needs attention, it
  lost its map, or it dropped off the network — on your phone, not only in the 360 app.
- **Protect your saved map**: pin the home map per floor, get an alert when the robot
  replaces it, and restore it from Home Assistant.
- **Manage no-go zones, virtual walls and schedules** from a dashboard (with undo), and
  run zone cleans drawn on the map.
- **Track consumables** and remind yourself to replace the filter or brushes.

## Known limitations

- Only the 360 S8 is supported, and one robot per bridge.
- **Not a cloud replacement yet**: the proxy still needs 360's registration, push key and
  cloud connection. A local registration mode exists but is unverified (`cloud_mode`).
- The robot's traffic must be routed through the Home Assistant host by your router; DNS
  overrides are not recommended ([`docs/ROUTING.md`](ROUTING.md)).
- **Unverified commands** (fan speed, spot/edge clean, room cleaning, find, restart, LED,
  gentle edges, carpet deep clean and recognition, kitchen last, hallways twice, voice
  volume) have not been tested on a real S8. They stay unavailable unless
  `enable_unverified` is on; use them only while watching the robot.
- While the robot is **asleep** (idle off the dock) it ignores settings; start/dock wake it.
  Auto-wake can wake it for other writes but may make it move briefly.
- **Room names and per-room settings** live in 360's cloud and are edited in the 360 app,
  unless the experimental *Rooms (local)* mode is on. Splitting/merging rooms is not supported.
- **Consumable resets** only change the bridge's baseline, not the robot's own counter.
- **Cleaning history** starts when the bridge first ran; older cloud history is not imported.
- **Saved-map names** set in Home Assistant don't sync to the 360 app, and the app's
  "in use" label can lag after a local map restore.
- Error-code texts come from 360's table shared across models, not an S8-specific one.
- Schedule weekday numbering assumes 0 = Sunday.

## Troubleshooting

### Logs and debug logging

- Add-on log: *Settings → Add-ons → 360 S8 Local → Log* (proxy and bridge).
- Integration debug logging: *Settings → Devices & services → 360 S8 Local → ⋮ → Enable
  debug logging*, reproduce the problem, then *Disable debug logging* to download the log.
  Or in `configuration.yaml`:

  ```yaml
  logger:
    default: warning
    logs:
      custom_components.s8_local: debug
  ```

- **Diagnostics**: *Settings → Devices & services → 360 S8 Local → ⋮ → Download
  diagnostics*. Tokens, serials and map ids are redacted; attach the file to an issue.

### Bridge unreachable ("Failed to connect to the bridge", entry "Retrying setup", entities unavailable)

The integration can't reach the bridge's HTTP API.

1. Check that the **360 S8 Local add-on is running** and its log shows no start errors.
2. Check host and port: with the add-on, host `127.0.0.1` and port = `bridge_port`
   (default 8787). Fix them with *⋮ → Reconfigure*.
3. For a separately run bridge, check that it listens on an address Home Assistant can
   reach (`S8_BIND`) and that the firewall allows port 8787 from Home Assistant.

The integration retries setup automatically and logs once when the bridge goes away and
once when it is back.

### Token rejected / "Bridge token changed" (re-authentication)

The bridge answered 401/403 (for example after `bridge_token` changed or `/data` was reset).

1. *Settings → Devices & services* shows the entry under *Attention required* (*Bridge token
   changed*): select **Reconfigure**/**Re-authenticate** and enter
   the current token (add-on `bridge_token` or `/data/bridge/token`; bridge `S8_TOKEN_FILE`).
2. Or restart the add-on: discovery re-sends the token and updates the entry.

### Two 360 S8 entries / old YAML entry

A leftover `s8_local:` block in `configuration.yaml` or a manual entry next to the add-on's.

1. Remove the `s8_local:` block (and its `!secret` entries in `secrets.yaml`) and restart.
   The block is ignored once an entry exists; a warning in the log reminds you.
2. Delete the extra entry under *Settings → Devices & services → 360 S8 Local*. A manual
   entry for the same bridge (`127.0.0.1:8787`) is taken over by add-on discovery automatically.

### Robot not connected (vacuum unavailable, *Robot connected* is `False`)

The bridge runs, but the robot's traffic doesn't reach the proxy.

1. In the add-on log, look for `/list/get`, the robot's push login and status updates.
2. Check `robot_ip` and that the log shows the iptables redirect.
3. Check the router's policy route for the robot (source, ports 80/443, inverted LAN
   destination, gateway = Home Assistant host, **sloppy/loose state**), then reset the
   robot's states or power-cycle it. See [`docs/ROUTING.md`](ROUTING.md#troubleshooting).
4. Make sure the robot is powered and on Wi-Fi (the 360 app sees it).

### Commands unavailable or refused

- **Vacuum and buttons unavailable while the robot is connected**: `enable_commands` is off.
- **An entity is always unavailable**: it is *unverified*; turn on `enable_unverified` only
  if you want to test it.
- **"robot is asleep"**: wake it with start/dock or turn on the *Auto-wake* switch.
- **Start / zone clean refused (off the saved map)**: the robot is not docked and not in a
  room of its saved map. Send it to the dock or carry it back onto the map first.
- **Map change refused**: the robot must be docked and `enable_map_restore` on.
- **Room rename/settings refused**: enable `rooms_local` + `enable_unverified`, and open and
  save the room settings once in the 360 app so the bridge has seen them.

## Removing the integration

This integration follows standard integration removal.

1. Go to *Settings → Devices & services*, select **360 S8 Local**, then on the entry
   ⋮ → **Delete**.
2. If you added `s8_local:` to `configuration.yaml`, remove that block and any related
   `!secret` entries in `secrets.yaml`, then restart Home Assistant.
3. Remove the integration's files: in HACS / the Marketplace, open **360 S8 Local** →
   ⋮ → **Remove**; for a manual install delete `/config/custom_components/s8_local`.
   Restart Home Assistant. Remove any dashboards or automations that used its entities.
4. **Stop and uninstall the add-on**: *Settings → Add-ons → 360 S8 Local → Uninstall*. Its
   iptables rules are removed when it stops; its data (`/data`, maps, history) is deleted
   with it.
5. **Remove the router policy route** for the robot (or set its gateway back to the
   default) and reset the robot's connection states, so the robot talks to 360's cloud
   directly again. Optionally remove the add-on repository from the add-on store.
