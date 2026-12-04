"""Multi-story maps: pick which saved map the robot uses (app: "use" on a map)."""
import logging
import aiohttp
from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from . import DOMAIN

_LOGGER = logging.getLogger(__name__)


class S8MapSelect(CoordinatorEntity, SelectEntity):
    _attr_has_entity_name = True
    _attr_name = 'Multi-story map'
    _attr_unique_id = '360_s8_multi_story_map'
    _attr_icon = 'mdi:layers-outline'
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, '360_s8')}, name='360 S8 robot vacuum', manufacturer='360')

    def _stories(self):
        return self.coordinator.data.get('stories') or []

    def _label(self, s):
        # Names must be unique for a select; append the date when two share a name.
        names = [x['name'] for x in self._stories()]
        return s['name'] if names.count(s['name']) == 1 else f"{s['name']} ({s['story_id'][-10:]})"

    @property
    def options(self):
        return [self._label(s) for s in self._stories() if s['restorable'] or s['active']]

    @property
    def current_option(self):
        for s in self._stories():
            if s['active']: return self._label(s)
        return None

    @property
    def available(self):
        status = self.coordinator.data.get('status', {})
        return super().available and status.get('map_restore_enabled', False)

    @property
    def extra_state_attributes(self):
        status = self.coordinator.data.get('status', {})
        return {'restore': status.get('map_restore'),
                'stories': [{k: s[k] for k in ('story_id', 'name', 'created_at', 'rooms', 'restorable', 'active')}
                            for s in self._stories()]}

    async def async_select_option(self, option):
        target = next((s for s in self._stories() if self._label(s) == option), None)
        if not target: raise HomeAssistantError(f'unknown map {option}')
        if target['active']: return
        try:
            await self.coordinator.post(f"/api/stories/{target['story_id']}/restore")
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'map change refused: {exc.message}') from exc
        await self.coordinator.async_request_refresh()


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([S8MapSelect(hass.data[DOMAIN][entry.entry_id])])
