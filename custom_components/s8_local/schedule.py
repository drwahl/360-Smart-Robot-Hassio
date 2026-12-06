"""Robot schedules (stored on the robot): one switch per cleaning schedule + DND switch."""
import logging
from datetime import timedelta
import aiohttp
from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator, UpdateFailed
from . import DOMAIN, device_info

_LOGGER = logging.getLogger(__name__)
DEVICE = device_info()


class ScheduleCoordinator(DataUpdateCoordinator):
    """Schedules change rarely and each read is a robot round-trip: poll every 5 min."""
    def __init__(self, hass, bridge):
        super().__init__(hass, _LOGGER, name='360 S8 schedule', update_interval=timedelta(minutes=5))
        self.bridge = bridge

    async def _async_update_data(self):
        try:
            return await self.bridge.get('/api/schedule', timeout=60)  # robot round-trip
        except aiohttp.ClientResponseError as exc:
            # 503 right after a bridge restart: no cache yet and the robot round-trip timed
            # out or the robot is asleep. Keep the last known schedule instead of going unavailable.
            if self.data and exc.status == 503: return self.data
            raise UpdateFailed(f'schedule unavailable: {exc.message or exc.status}') from exc
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            if self.data: return self.data
            raise UpdateFailed(f'schedule unavailable: {exc}') from exc

    async def change(self, path, body=None):
        try:
            view = await self.bridge.post(path, body or {}, timeout=150)
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8 schedule: {exc.message}') from exc
        self.async_set_updated_data(view)
        return view


def label(e):
    if e['type'] == 'do_not_disturb': return f"Do not disturb {e['start']}–{e['end']}"
    if e['type'] == 'once':
        from datetime import datetime
        return 'Schedule once ' + datetime.fromtimestamp(e['at']).strftime('%Y-%m-%d %H:%M')
    days = e['days']
    d = 'daily' if len(days) == 7 else ('weekdays' if days == ['mon','tue','wed','thu','fri'] else
                                        ('weekends' if days == ['sun','sat'] else ','.join(days)))
    return f"Schedule {e['time']} {d}"


def schedule_key(e, slot):
    """Stable key from the bridge (`id`, kept across edits of other entries); slot as a fallback
    for an older bridge without ids."""
    return e.get('id') or str(slot)


class ScheduleSwitch(CoordinatorEntity, SwitchEntity):
    """Enable/disable one robot schedule. Identity is the bridge's stable schedule id, so deleting
    an earlier schedule doesn't move this switch onto another entry."""
    _attr_has_entity_name = True
    _attr_device_info = DEVICE
    _attr_icon = 'mdi:calendar-clock'

    def __init__(self, coordinator, key):
        super().__init__(coordinator)
        self.key = key
        self._attr_unique_id = f'360_s8_schedule_{key}'

    def _cleaning(self):
        entries = (self.coordinator.data or {}).get('entries') or []
        return [e for e in entries if e['type'] != 'do_not_disturb']

    def _entry(self):
        return next((e for n, e in enumerate(self._cleaning()) if schedule_key(e, n) == self.key), None)

    def _number(self):
        """1-based number used by the update/delete services (position among cleaning schedules)."""
        return next((n + 1 for n, e in enumerate(self._cleaning()) if schedule_key(e, n) == self.key), None)

    @property
    def available(self):
        return super().available and self._entry() is not None

    @property
    def name(self):
        e = self._entry()
        return label(e) if e else 'Schedule'

    @property
    def is_on(self):
        e = self._entry(); return bool(e and e['enabled'])

    @property
    def extra_state_attributes(self):
        e = self._entry()
        return dict(e, number=self._number()) if e else {}

    async def _set(self, on):
        e = self._entry()
        if not e: raise HomeAssistantError('schedule no longer exists')
        await self.coordinator.change(f"/api/schedule/{e['index']}/update", {'enabled': on})

    async def async_turn_on(self, **kw): await self._set(True)
    async def async_turn_off(self, **kw): await self._set(False)


class DndSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_device_info = DEVICE
    _attr_unique_id = '360_s8_do_not_disturb'
    _attr_icon = 'mdi:sleep'

    def _entry(self):
        return next((e for e in (self.coordinator.data or {}).get('entries') or []
                     if e['type'] == 'do_not_disturb'), None)

    @property
    def available(self): return super().available and self._entry() is not None

    @property
    def name(self):
        e = self._entry(); return label(e) if e else 'Do not disturb'

    @property
    def is_on(self):
        e = self._entry(); return bool(e and e['enabled'])

    @property
    def extra_state_attributes(self): return dict(self._entry() or {})

    async def async_turn_on(self, **kw): await self.coordinator.change('/api/schedule/dnd', {'enabled': True})
    async def async_turn_off(self, **kw): await self.coordinator.change('/api/schedule/dnd', {'enabled': False})


MAX_SLOTS = 10
OLD_SLOT_ID = '360_s8_schedule_{}'  # pre-0.3 unique_id: position among cleaning schedules


def setup_dynamic(sched, async_add_entities):
    """Add a switch for each cleaning schedule as it appears (keyed by the bridge's stable id),
    and drop the switch of a schedule deleted on the robot."""
    from homeassistant.helpers import entity_registry as er
    reg = er.async_get(sched.hass)
    added: dict = {}  # key -> ScheduleSwitch
    migrated = [False]

    def _keys():
        entries = (sched.data or {}).get('entries') or []
        cleaning = [e for e in entries if e['type'] != 'do_not_disturb'][:MAX_SLOTS]
        return [schedule_key(e, n) for n, e in enumerate(cleaning)], all(e.get('id') for e in cleaning)

    def _migrate(keys):
        """Move entities from the old slot-based unique_ids onto the stable ids once, keeping
        their entity_id and history."""
        for n, key in enumerate(keys):
            old = reg.async_get_entity_id('switch', DOMAIN, OLD_SLOT_ID.format(n))
            new_uid = f'360_s8_schedule_{key}'
            if old and reg.async_get_entity_id('switch', DOMAIN, new_uid) is None:
                reg.async_update_entity(old, new_unique_id=new_uid)
        migrated[0] = True

    def _sync():
        if not sched.data: return
        keys, stable = _keys()
        if stable and not migrated[0]: _migrate(keys)
        new = [ScheduleSwitch(sched, k) for k in keys if k not in added]
        added.update((s.key, s) for s in new)
        if new: async_add_entities(new)
        # A schedule gone from a fresh read was deleted (from HA or the app): remove its switch.
        if stable and not sched.data.get('stale'):
            for k in [k for k in added if k not in keys]:
                ent = added.pop(k)
                if ent.entity_id and reg.async_get(ent.entity_id):
                    reg.async_remove(ent.entity_id)

    _sync()
    async_add_entities([DndSwitch(sched)])
    return sched.async_add_listener(_sync)
