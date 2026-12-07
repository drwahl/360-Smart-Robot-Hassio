"""Water level and volume (settings, unverified on the S8)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from .coordinator import S8ConfigEntry, S8Coordinator
from .entity import S8Entity

PARALLEL_UPDATES = 1  # one bridge request at a time


class S8Volume(S8Entity[S8Coordinator], NumberEntity):
    _attr_translation_key = 'voice_volume'
    _attr_unique_id = '360_s8_setting_volume'
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 10
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def _status(self) -> dict[str, Any]: return self.bridge_status

    @property
    def available(self) -> bool:
        s = self._status()
        return bool(super().available and s.get('commands_enabled', False)
                    and s.get('unverified_enabled', False))

    @property
    def native_value(self) -> float | None:
        vol = (self._status().get('status') or {}).get('vol')
        return None if vol is None else float(vol)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.command('/api/setting/volume', {'value': int(value)})


async def async_setup_entry(hass: HomeAssistant, entry: S8ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([S8Volume(entry.runtime_data.coordinator)])
