"""Robot schedules (stored on the robot): one switch per cleaning schedule + DND switch.
(ScheduleCoordinator lives in coordinator.py.)"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from .const import DOMAIN
from .coordinator import ScheduleCoordinator
from .entity import S8Entity


Schedule = dict[str, Any]


def label(e: Schedule) -> str:
    if e['type'] == 'do_not_disturb': return f"Do not disturb {e['start']}–{e['end']}"
    if e['type'] == 'once':
        return 'Schedule once ' + datetime.fromtimestamp(e['at']).strftime('%Y-%m-%d %H:%M')
    days: list[str] = e['days']
    d = 'daily' if len(days) == 7 else ('weekdays' if days == ['mon','tue','wed','thu','fri'] else
                                        ('weekends' if days == ['sun','sat'] else ','.join(days)))
    return f"Schedule {e['time']} {d}"


def schedule_key(e: Schedule, slot: int) -> str:
    """Stable key from the bridge (`id`, kept across edits of other entries); slot as a fallback
    for an older bridge without ids."""
    return str(e.get('id') or slot)


class ScheduleSwitch(S8Entity[ScheduleCoordinator], SwitchEntity):
    """Enable/disable one robot schedule. Identity is the bridge's stable schedule id, so deleting
    an earlier schedule doesn't move this switch onto another entry."""
    _attr_translation_key = 'schedule'
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: ScheduleCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self.key = key
        self._attr_unique_id = f'360_s8_schedule_{key}'

    def _cleaning(self) -> list[Schedule]:
        entries: list[Schedule] = (self.coordinator.data or {}).get('entries') or []
        return [e for e in entries if e['type'] != 'do_not_disturb']

    def _entry(self) -> Schedule | None:
        return next((e for n, e in enumerate(self._cleaning()) if schedule_key(e, n) == self.key), None)

    def _number(self) -> int | None:
        """1-based number used by the update/delete services (position among cleaning schedules)."""
        return next((n + 1 for n, e in enumerate(self._cleaning()) if schedule_key(e, n) == self.key), None)

    @property
    def available(self) -> bool:
        return super().available and self._entry() is not None

    @property
    def name(self) -> str:
        e = self._entry()
        return label(e) if e else 'Schedule'

    @property
    def is_on(self) -> bool:
        e = self._entry(); return bool(e and e['enabled'])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        e = self._entry()
        return dict(e, number=self._number()) if e else {}

    async def _set(self, on: bool) -> None:
        e = self._entry()
        if not e: raise ServiceValidationError(translation_domain=DOMAIN, translation_key='schedule_gone')
        await self.coordinator.change(f"/api/schedule/{e['index']}/update", {'enabled': on})

    async def async_turn_on(self, **kw: Any) -> None: await self._set(True)
    async def async_turn_off(self, **kw: Any) -> None: await self._set(False)


class DndSwitch(S8Entity[ScheduleCoordinator], SwitchEntity):
    _attr_unique_id = '360_s8_do_not_disturb'
    _attr_translation_key = 'do_not_disturb'
    _attr_entity_category = EntityCategory.CONFIG

    def _entry(self) -> Schedule | None:
        return next((e for e in (self.coordinator.data or {}).get('entries') or []
                     if e['type'] == 'do_not_disturb'), None)

    @property
    def available(self) -> bool: return super().available and self._entry() is not None

    @property
    def name(self) -> str:
        e = self._entry(); return label(e) if e else 'Do not disturb'

    @property
    def is_on(self) -> bool:
        e = self._entry(); return bool(e and e['enabled'])

    @property
    def extra_state_attributes(self) -> dict[str, Any]: return dict(self._entry() or {})

    async def async_turn_on(self, **kw: Any) -> None: await self.coordinator.change('/api/schedule/dnd', {'enabled': True})
    async def async_turn_off(self, **kw: Any) -> None: await self.coordinator.change('/api/schedule/dnd', {'enabled': False})


MAX_SLOTS = 10
OLD_SLOT_ID = '360_s8_schedule_{}'  # pre-0.3 unique_id: position among cleaning schedules


def setup_dynamic(sched: ScheduleCoordinator,
                  async_add_entities: AddConfigEntryEntitiesCallback) -> CALLBACK_TYPE:
    """Add a switch for each cleaning schedule as it appears (keyed by the bridge's stable id),
    and drop the switch of a schedule deleted on the robot."""
    reg = er.async_get(sched.hass)
    added: dict[str, ScheduleSwitch] = {}  # key -> ScheduleSwitch
    migrated = [False]

    def _keys() -> tuple[list[str], bool]:
        entries: list[Schedule] = (sched.data or {}).get('entries') or []
        cleaning = [e for e in entries if e['type'] != 'do_not_disturb'][:MAX_SLOTS]
        return [schedule_key(e, n) for n, e in enumerate(cleaning)], all(e.get('id') for e in cleaning)

    def _migrate(keys: list[str]) -> None:
        """Move entities from the old slot-based unique_ids onto the stable ids once, keeping
        their entity_id and history."""
        for n, key in enumerate(keys):
            old = reg.async_get_entity_id('switch', DOMAIN, OLD_SLOT_ID.format(n))
            new_uid = f'360_s8_schedule_{key}'
            if old and reg.async_get_entity_id('switch', DOMAIN, new_uid) is None:
                reg.async_update_entity(old, new_unique_id=new_uid)
        migrated[0] = True

    def _sync() -> None:
        if not sched.data: return
        keys, stable = _keys()
        if stable and not migrated[0]: _migrate(keys)
        new: list[ScheduleSwitch] = [ScheduleSwitch(sched, k) for k in keys if k not in added]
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
