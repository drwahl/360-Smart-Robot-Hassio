"""Map snapshot from the locally stored floor plan, not vendor cloud."""
from __future__ import annotations

from homeassistant.components.camera import Camera
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
import aiohttp
from .coordinator import S8ConfigEntry, S8Coordinator
from .entity import device_info

PARALLEL_UPDATES = 1  # one image request at a time

class S8Map(Camera):
    _attr_has_entity_name=True
    _attr_translation_key='map'
    _attr_unique_id='360_s8_map'
    def __init__(self,coordinator:S8Coordinator) -> None:
        super().__init__()
        self._attr_device_info=device_info(coordinator.data)
        self.coordinator=coordinator
        self.content_type='image/png'
    async def async_camera_image(self, width: int | None = None,
                                 height: int | None = None) -> bytes | None:
        try: return await self.coordinator.get_bytes('/api/maps/current.png')
        except (aiohttp.ClientError,TimeoutError): return None
    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))

async def async_setup_entry(hass: HomeAssistant, entry: S8ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([S8Map(entry.runtime_data.coordinator)])
