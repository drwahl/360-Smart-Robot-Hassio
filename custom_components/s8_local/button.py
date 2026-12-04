"""Consumable reset buttons (local baseline) and quick actions."""
import aiohttp
from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from . import DOMAIN

DEVICE = DeviceInfo(identifiers={(DOMAIN, '360_s8')}, name='360 S8 robot vacuum', manufacturer='360')
CONSUMABLES = {'filter': 'Filter', 'mainBrush': 'Main brush', 'sideBrush': 'Side brush', 'sensor': 'Sensors'}


class S8Button(CoordinatorEntity, ButtonEntity):
    _attr_has_entity_name = True
    _attr_device_info = DEVICE

    def __init__(self, coordinator, key, name, path, *, needs_commands=False, unverified=False,
                 category=None, icon=None):
        super().__init__(coordinator)
        self.path, self.needs_commands, self.unverified = path, needs_commands, unverified
        self._attr_unique_id = f'360_s8_button_{key}'
        self._attr_name = name
        self._attr_entity_category = category
        self._attr_icon = icon

    @property
    def available(self):
        s = self.coordinator.data.get('status') or {}
        if self.needs_commands and not s.get('commands_enabled'): return False
        if self.unverified and not s.get('unverified_enabled'): return False
        return super().available

    async def async_press(self):
        try:
            await self.coordinator.post(self.path, {})
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8: {exc.message}') from exc
        await self.coordinator.async_request_refresh()


async def async_setup_entry(hass, entry, async_add_entities):
    c = hass.data[DOMAIN][entry.entry_id]
    buttons = [S8Button(c, f'reset_{k}', f'Reset {v.lower()} counter', f'/api/materials/{k}/reset',
                        category=EntityCategory.CONFIG, icon='mdi:restore') for k, v in CONSUMABLES.items()]
    buttons += [
        S8Button(c, 'edge_clean', 'Edge clean', '/api/command/edge', needs_commands=True, unverified=True,
                 icon='mdi:border-outside'),
        S8Button(c, 'spot_clean', 'Spot clean', '/api/command/spot', needs_commands=True, unverified=True,
                 icon='mdi:target'),
    ]
    async_add_entities(buttons)
