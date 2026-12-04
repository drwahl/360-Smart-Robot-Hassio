"""Water level and volume (settings, unverified on the S8)."""
import aiohttp
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from . import DOMAIN


class S8Volume(CoordinatorEntity, NumberEntity):
    _attr_has_entity_name = True
    _attr_name = 'Voice volume'
    _attr_unique_id = '360_s8_setting_volume'
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 10
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER
    _attr_icon = 'mdi:volume-high'
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, '360_s8')}, name='360 S8 robot vacuum', manufacturer='360')

    def _status(self): return self.coordinator.data.get('status') or {}

    @property
    def available(self):
        s = self._status()
        return super().available and s.get('commands_enabled', False) and s.get('unverified_enabled', False)

    @property
    def native_value(self):
        return (self._status().get('status') or {}).get('vol')

    async def async_set_native_value(self, value):
        try:
            await self.coordinator.post('/api/setting/volume', {'value': int(value)})
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8: {exc.message}') from exc
        await self.coordinator.async_request_refresh()


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([S8Volume(hass.data[DOMAIN][entry.entry_id])])
