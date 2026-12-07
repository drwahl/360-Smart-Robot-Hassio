"""Water level and volume (settings, unverified on the S8)."""
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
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
    _attr_icon = 'mdi:volume-high'

    def _status(self): return self.coordinator.data.get('status') or {}

    @property
    def available(self):
        s = self._status()
        return super().available and s.get('commands_enabled', False) and s.get('unverified_enabled', False)

    @property
    def native_value(self):
        return (self._status().get('status') or {}).get('vol')

    async def async_set_native_value(self, value):
        await self.coordinator.command('/api/setting/volume', {'value': int(value)})


async def async_setup_entry(hass, entry: S8ConfigEntry, async_add_entities):
    async_add_entities([S8Volume(entry.runtime_data.coordinator)])
