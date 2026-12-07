"""s8_local.* actions. Registered once in async_setup (action-setup); each call resolves the
targeted loaded config entry (optional `config_entry_id`, else the only loaded entry)."""
from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import S8Coordinator, ScheduleCoordinator, async_get_data
from .story_list import find_map

ALL_DAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat']
SUCTION = ['quiet', 'auto', 'strong', 'max']

_ENTRY = {vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string}
_DAYS = vol.All(cv.ensure_list, [vol.In(ALL_DAYS)])
_COMMON = {vol.Optional('rooms'): vol.All(cv.ensure_list, [vol.Coerce(int)]),
           vol.Optional('suction'): vol.In(SUCTION),
           vol.Optional('water'): vol.In([0, 1, 2, 3]),
           vol.Optional('passes'): vol.In([1, 2]),
           vol.Optional('enabled'): cv.boolean}
_SCHEDULE_NO = vol.All(vol.Coerce(int), vol.Range(min=1))
_SNAPSHOT = vol.All(vol.Coerce(int), vol.Range(min=1))
_COORD = vol.All(vol.Coerce(int), vol.Range(min=-100000, max=100000))
_ROOM = vol.Any(vol.All(vol.Coerce(int), vol.Range(min=0, max=63)), cv.string)
_TIMING = {vol.Optional('time'): cv.time, vol.Optional('days'): _DAYS,
           vol.Optional('at'): cv.datetime}

SCHEMAS: dict[str, vol.Schema] = {
    'add_schedule': vol.Schema({**_ENTRY, **_TIMING, **_COMMON}),
    'update_schedule': vol.Schema({**_ENTRY, vol.Required('schedule'): _SCHEDULE_NO,
                                   **_TIMING, **_COMMON}),
    'delete_schedule': vol.Schema({**_ENTRY, vol.Required('schedule'): _SCHEDULE_NO}),
    'set_do_not_disturb': vol.Schema({**_ENTRY, vol.Optional('start'): cv.time,
                                      vol.Optional('end'): cv.time,
                                      vol.Optional('enabled'): cv.boolean}),
    'add_zone': vol.Schema({
        **_ENTRY, vol.Required('type'): vol.In(['no_go', 'no_mop', 'wall']),
        vol.Exclusive('rect', 'shape'): vol.All(cv.ensure_list, [_COORD], vol.Length(min=4, max=4)),
        vol.Exclusive('points', 'shape'): vol.All(
            cv.ensure_list, [vol.All(cv.ensure_list, [_COORD], vol.Length(min=2, max=2))])}),
    'delete_zone': vol.Schema({**_ENTRY, vol.Required('zone_id'): vol.All(vol.Coerce(int),
                                                                           vol.Range(min=0))}),
    'undo_zone_change': vol.Schema({**_ENTRY, vol.Optional('snapshot'): _SNAPSHOT}),
    'rename_map': vol.Schema({**_ENTRY, vol.Optional('map'): cv.string,
                              vol.Required('name'): vol.All(cv.string, vol.Length(min=1, max=64))}),
    'pin_map': vol.Schema({**_ENTRY, vol.Optional('map'): cv.string,
                           vol.Optional('unpin', default=False): cv.boolean}),
    'hide_map': vol.Schema({**_ENTRY, vol.Required('map'): vol.All(cv.string, vol.Length(min=1)),
                            vol.Optional('unhide', default=False): cv.boolean}),
    'restore_pinned_map': vol.Schema({**_ENTRY, vol.Optional('map'): cv.string}),
    'rename_room': vol.Schema({**_ENTRY, vol.Required('room'): _ROOM,
                               vol.Required('name'): vol.All(cv.string, vol.Length(min=1, max=24))}),
    'set_room': vol.Schema({**_ENTRY, vol.Required('room'): _ROOM,
                            vol.Optional('suction'): vol.In(SUCTION),
                            vol.Optional('water'): vol.All(vol.Coerce(int), vol.In([0, 1, 2, 3])),
                            vol.Optional('passes'): vol.All(vol.Coerce(int), vol.In([1, 2]))}),
    'undo_room_change': vol.Schema({**_ENTRY, vol.Optional('snapshot'): _SNAPSHOT}),
    'clean_area': vol.Schema({**_ENTRY, vol.Required('rects'): vol.All(cv.ensure_list,
                                                                        vol.Length(min=1, max=5))}),
}


def _bridge(hass: HomeAssistant, call: ServiceCall) -> S8Coordinator:
    return async_get_data(hass, call.data.get(ATTR_CONFIG_ENTRY_ID)).coordinator


def _sched(hass: HomeAssistant, call: ServiceCall) -> ScheduleCoordinator:
    return async_get_data(hass, call.data.get(ATTR_CONFIG_ENTRY_ID)).schedule


def _body(call: ServiceCall) -> dict[str, Any]:
    b = {k: v for k, v in call.data.items() if k not in ('schedule', ATTR_CONFIG_ENTRY_ID)}
    if 'time' in b:
        b['time'] = b['time'].strftime('%H:%M') if hasattr(b['time'], 'strftime') else str(b['time'])[:5]
    if 'at' in b:
        at = b['at']
        if at.tzinfo is None:
            at = at.replace(tzinfo=dt_util.get_default_time_zone())
        b['at'] = int(at.timestamp())
    return b


def _schedule_index(sched: ScheduleCoordinator, n: int) -> int:
    """`schedule` is the 1-based number shown in HA (cleaning schedules only)."""
    entries = (sched.data or {}).get('entries') or []
    cleaning = [e for e in entries if e['type'] != 'do_not_disturb']
    if not 1 <= n <= len(cleaning):
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key='no_schedule',
                                     translation_placeholders={'number': str(n)})
    return int(cleaning[n - 1]['index'])


def _match_map(bridge: S8Coordinator, target: str | None) -> str:
    """Find one saved map by id or name (hidden ones too); empty = the map in use."""
    data = bridge.data or {}
    stories = data.get('all_stories') or data.get('stories') or []
    match = find_map(stories, target)
    if len(match) != 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key='no_single_map',
                                     translation_placeholders={'target': str(target or '')})
    return str(match[0]['story_id'])


def _room_id(bridge: S8Coordinator, value: Any) -> int:
    """`room` is a room id or its current name (as shown by vacuum segments)."""
    target = str(value).strip()
    if target.isdigit():
        return int(target)
    rooms = ((bridge.data or {}).get('rooms') or {}).get('rooms') or []
    match = [r for r in rooms if r['name'].casefold() == target.casefold()]
    if len(match) != 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key='no_single_room',
                                     translation_placeholders={'target': target})
    return int(match[0]['id'])


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register every s8_local action (called from async_setup)."""

    # ---- schedules (stored on the robot) ----
    async def add_schedule(call: ServiceCall) -> None:
        sched = _sched(hass, call)
        b = _body(call)
        if ('time' in b) == ('at' in b):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key='schedule_timing')
        if 'time' in b and 'days' not in b:
            b['days'] = list(ALL_DAYS)
        await sched.change('/api/schedule/add', b)

    async def update_schedule(call: ServiceCall) -> None:
        sched = _sched(hass, call)
        await sched.change(f"/api/schedule/{_schedule_index(sched, call.data['schedule'])}/update",
                           _body(call))

    async def delete_schedule(call: ServiceCall) -> None:
        sched = _sched(hass, call)
        await sched.change(f"/api/schedule/{_schedule_index(sched, call.data['schedule'])}/delete")

    async def set_do_not_disturb(call: ServiceCall) -> None:
        sched = _sched(hass, call)
        b = {k: (v.strftime('%H:%M') if hasattr(v, 'strftime') else v)
             for k, v in call.data.items() if k != ATTR_CONFIG_ENTRY_ID}
        await sched.change('/api/schedule/dnd', b)

    # ---- zones ----
    async def add_zone(call: ServiceCall) -> None:
        b: dict[str, Any] = {'type': call.data['type']}
        for k in ('rect', 'points'):
            if k in call.data:
                b[k] = call.data[k]
        await _bridge(hass, call).command('/api/zones/add', b, timeout=60, what='360 S8 zones')

    async def delete_zone(call: ServiceCall) -> None:
        await _bridge(hass, call).command(f"/api/zones/{call.data['zone_id']}/delete", {},
                                          timeout=60, what='360 S8 zones')

    async def undo_zone_change(call: ServiceCall) -> None:
        bridge = _bridge(hass, call)
        snap = call.data.get('snapshot')
        if snap is None:
            snaps = ((bridge.data or {}).get('zones') or {}).get('snapshots') or []
            if not snaps:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key='no_zone_snapshot')
            snap = snaps[0]['id']
        await bridge.command(f'/api/zones/restore/{snap}', {}, timeout=60, what='360 S8 zones')

    # ---- saved-map names (kept in the bridge; 360's cloud names are not visible locally) ----
    async def rename_map(call: ServiceCall) -> None:
        bridge = _bridge(hass, call)
        stories = (bridge.data or {}).get('stories') or []
        target = call.data.get('map')
        match = ([s for s in stories if target in (s['story_id'], s['name'])] if target
                 else [s for s in stories if s.get('active')])
        if len(match) != 1:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key='no_single_map',
                                         translation_placeholders={'target': str(target or '')})
        await bridge.command(f"/api/stories/{match[0]['story_id']}/name", {'name': call.data['name']})

    # ---- pinned "home" maps and hiding stale maps (bridge metadata only) ----
    async def pin_map(call: ServiceCall) -> None:
        bridge = _bridge(hass, call)
        sid = _match_map(bridge, call.data.get('map'))
        await bridge.command(f"/api/stories/{sid}/{'unpin' if call.data.get('unpin') else 'pin'}")

    async def hide_map(call: ServiceCall) -> None:
        bridge = _bridge(hass, call)
        sid = _match_map(bridge, call.data.get('map'))
        await bridge.command(f"/api/stories/{sid}/{'unhide' if call.data.get('unhide') else 'hide'}")

    async def restore_pinned_map(call: ServiceCall) -> None:
        bridge = _bridge(hass, call)
        body = {'story_id': _match_map(bridge, call.data['map'])} if call.data.get('map') else {}
        await bridge.command('/api/stories/pinned/restore', body)

    # ---- rooms (local): names + per-room settings served to the robot by the bridge ----
    async def rename_room(call: ServiceCall) -> None:
        bridge = _bridge(hass, call)
        await bridge.command(f"/api/rooms/{_room_id(bridge, call.data['room'])}",
                             {'name': call.data['name']}, timeout=90, what='360 S8 rooms')

    async def set_room(call: ServiceCall) -> None:
        bridge = _bridge(hass, call)
        body = {k: call.data[k] for k in ('suction', 'water', 'passes', 'name') if k in call.data}
        if not body:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key='room_settings_missing')
        await bridge.command(f"/api/rooms/{_room_id(bridge, call.data['room'])}", body,
                             timeout=90, what='360 S8 rooms')

    async def undo_room_change(call: ServiceCall) -> None:
        snap = call.data.get('snapshot')
        await _bridge(hass, call).command('/api/rooms/restore' + (f'/{snap}' if snap else ''), {},
                                          timeout=90, what='360 S8 rooms')

    async def clean_area(call: ServiceCall) -> None:
        bridge = _bridge(hass, call)
        rects = call.data['rects']
        if rects and not isinstance(rects[0], list):
            rects = [rects]  # a single [x1,y1,x2,y2]
        await bridge.command('/api/clean_areas', {'rects': rects}, timeout=90,
                             what='360 S8 zone clean')

    handlers = {
        'add_schedule': add_schedule, 'update_schedule': update_schedule,
        'delete_schedule': delete_schedule, 'set_do_not_disturb': set_do_not_disturb,
        'add_zone': add_zone, 'delete_zone': delete_zone, 'undo_zone_change': undo_zone_change,
        'rename_map': rename_map, 'pin_map': pin_map, 'hide_map': hide_map,
        'restore_pinned_map': restore_pinned_map, 'rename_room': rename_room,
        'set_room': set_room, 'undo_room_change': undo_room_change, 'clean_area': clean_area,
    }
    for name, handler in handlers.items():
        hass.services.async_register(DOMAIN, name, handler, schema=SCHEMAS[name])
