"""Multi-story maps: pick which saved map the robot uses (app: "use" on a map).

The bridge's /api/stories already hides throwaway/stale maps (see `visible` /
`hidden_reason`; ?all=1 lists everything) and puts pinned "home" maps first."""
import logging
from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import ServiceValidationError
from .const import DOMAIN
from .coordinator import S8ConfigEntry, S8Coordinator
from .entity import S8Entity
from .story_list import selectable, label

_LOGGER = logging.getLogger(__name__)
PARALLEL_UPDATES = 1  # one bridge request at a time


class S8MapSelect(S8Entity[S8Coordinator], SelectEntity):
    _attr_translation_key = 'multi_story_map'
    _attr_unique_id = '360_s8_multi_story_map'
    _attr_icon = 'mdi:layers-outline'

    def _stories(self):
        return selectable(self.data.get('stories'))

    def _label(self, s):
        return label(s, self._stories())

    @property
    def options(self):
        return [self._label(s) for s in self._stories()]

    @property
    def current_option(self):
        for s in self._stories():
            if s['active']: return self._label(s)
        return None

    @property
    def available(self):
        status = self.bridge_status
        return super().available and status.get('map_restore_enabled', False)

    @property
    def extra_state_attributes(self):
        status = self.bridge_status
        return {'restore': status.get('map_restore'),
                'pinned_map': status.get('pinned_map'),
                'stories': [{k: s.get(k) for k in ('story_id', 'name', 'created_at', 'rooms', 'restorable',
                                                    'active', 'pinned')}
                            for s in self._stories()]}

    async def async_select_option(self, option):
        target = next((s for s in self._stories() if self._label(s) == option), None)
        if not target:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key='unknown_map',
                                         translation_placeholders={'option': option})
        if target['active']: return
        await self.coordinator.command(f"/api/stories/{target['story_id']}/restore",
                                       what='map change refused')


async def async_setup_entry(hass, entry: S8ConfigEntry, async_add_entities):
    async_add_entities([S8MapSelect(entry.runtime_data.coordinator)])
