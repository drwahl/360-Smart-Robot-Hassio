"""Problem indicator: on while the robot reports any active error / is lost."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from .coordinator import S8ConfigEntry, S8Coordinator
from .entity import S8Entity

PARALLEL_UPDATES = 0  # read-only; the coordinator polls


class S8Problem(S8Entity[S8Coordinator], BinarySensorEntity):
    _attr_translation_key = 'problem'
    _attr_unique_id = '360_s8_problem'
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def _active(self) -> list[dict[str, Any]]:
        active: list[dict[str, Any]] = (self.coordinator.data.get('alerts') or {}).get('active') or []
        return active

    @property
    def is_on(self) -> bool:
        return bool(self._active())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        active = self._active()
        return {'alerts': [a['message'] for a in active],
                'categories': sorted({a['category'] for a in active}),
                'codes': [f"{a['source']}:{a['code']}" for a in active]}


class S8Asleep(S8Entity[S8Coordinator], BinarySensorEntity):
    """On while the robot is dormant: it ignores remote commands until woken physically."""
    _attr_translation_key = 'asleep'
    _attr_unique_id = '360_s8_asleep'

    @property
    def is_on(self) -> bool:
        return bool((self.coordinator.data.get('status') or {}).get('asleep'))


async def async_setup_entry(hass: HomeAssistant, entry: S8ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    c = entry.runtime_data.coordinator
    async_add_entities([S8Problem(c), S8Asleep(c)])
