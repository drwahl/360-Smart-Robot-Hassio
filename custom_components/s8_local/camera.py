"""Map snapshot from the locally stored floor plan, not vendor cloud."""
from homeassistant.components.camera import Camera
from homeassistant.helpers.entity import DeviceInfo
from . import DOMAIN

class S8Map(Camera):
    _attr_has_entity_name=True
    _attr_name='Map'
    _attr_unique_id='360_s8_map'
    _attr_device_info=DeviceInfo(identifiers={(DOMAIN,'360_s8')},name='360 S8 robot vacuum',manufacturer='360')
    def __init__(self,coordinator):
        super().__init__()
        self.coordinator=coordinator
        self.content_type='image/png'
    async def async_camera_image(self,width=None,height=None):
        try: return await self.coordinator.get('/api/maps/current.png',as_bytes=True)
        except Exception: return None

async def async_setup_entry(hass,entry,async_add_entities):
    async_add_entities([S8Map(hass.data[DOMAIN][entry.entry_id])])
