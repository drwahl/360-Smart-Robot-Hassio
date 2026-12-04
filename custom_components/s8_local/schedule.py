"""Robot schedules (stored on the robot): one switch per cleaning schedule + DND switch."""
import logging
from datetime import timedelta
import aiohttp
from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator, UpdateFailed
from . import DOMAIN

_LOGGER = logging.getLogger(__name__)
DEVICE = DeviceInfo(identifiers={(DOMAIN, '360_s8')}, name='360 S8 robot vacuum', manufacturer='360')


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


class ScheduleSwitch(CoordinatorEntity, SwitchEntity):
    """Enable/disable one robot schedule. Identity follows the entry's position on the robot."""
    _attr_has_entity_name = True
    _attr_device_info = DEVICE
    _attr_icon = 'mdi:calendar-clock'

    def __init__(self, coordinator, slot):
        super().__init__(coordinator)
        self.slot = slot
        self._attr_unique_id = f'360_s8_schedule_{slot}'

    def _entry(self):
        entries = (self.coordinator.data or {}).get('entries') or []
        cleaning = [e for e in entries if e['type'] != 'do_not_disturb']
        return cleaning[self.slot] if self.slot < len(cleaning) else None

    @property
    def available(self):
        return super().available and self._entry() is not None

    @property
    def name(self):
        e = self._entry()
        return label(e) if e else f'Schedule {self.slot + 1}'

    @property
    def is_on(self):
        e = self._entry(); return bool(e and e['enabled'])

    @property
    def extra_state_attributes(self):
        return dict(self._entry() or {})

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


def setup_dynamic(sched, async_add_entities):
    """Add a switch for each cleaning schedule as it appears (slot = position among schedules)."""
    added = set()

    def _sync():
        entries = (sched.data or {}).get('entries') or []
        n = min(sum(e['type'] != 'do_not_disturb' for e in entries), MAX_SLOTS)
        new = [ScheduleSwitch(sched, i) for i in range(n) if i not in added]
        added.update(s.slot for s in new)
        if new: async_add_entities(new)

    _sync()
    async_add_entities([DndSwitch(sched)])
    return sched.async_add_listener(_sync)
