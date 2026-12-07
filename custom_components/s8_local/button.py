"""Consumable reset buttons (local baseline) and quick actions."""
from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from .coordinator import S8ConfigEntry, S8Coordinator
from .entity import S8Entity
from .rules import ACTION_BUTTONS, command_available

PARALLEL_UPDATES = 1  # one bridge request at a time
# Consumable key (bridge path, unique_id) -> translation_key of its reset button
CONSUMABLES = {'filter': 'reset_filter', 'mainBrush': 'reset_main_brush', 'sideBrush': 'reset_side_brush',
               'sensor': 'reset_sensor'}


class S8Button(S8Entity[S8Coordinator], ButtonEntity):

    def __init__(self, coordinator: S8Coordinator, key: str, translation_key: str, path: str, *,
                 needs_commands: bool = False, unverified: bool = False,
                 category: EntityCategory | None = None) -> None:
        super().__init__(coordinator)
        self.path, self.needs_commands, self.unverified = path, needs_commands, unverified
        self._attr_unique_id = f'360_s8_button_{key}'
        self._attr_translation_key = translation_key
        self._attr_entity_category = category
        if key == 'reboot':
            self._attr_device_class = ButtonDeviceClass.RESTART

    @property
    def available(self) -> bool:
        s = self.coordinator.data.get('status') or {}
        return command_available(s, self.needs_commands, self.unverified) and super().available

    async def async_press(self) -> None:
        await self.coordinator.command(self.path, {})


async def async_setup_entry(hass: HomeAssistant, entry: S8ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    c = entry.runtime_data.coordinator
    buttons = [S8Button(c, f'reset_{k}', v, f'/api/materials/{k}/reset',
                        category=EntityCategory.CONFIG) for k, v in CONSUMABLES.items()]
    # Unverified actions (edge, spot, find, restart) stay unavailable unless the bridge runs
    # with S8_ENABLE_COMMANDS=true and S8_ENABLE_UNVERIFIED=true.
    buttons += [S8Button(c, key, key, path, needs_commands=True, unverified=unverified,
                         category=EntityCategory.CONFIG if config else None)
                for key, (path, unverified, config) in ACTION_BUTTONS.items()]
    async_add_entities(buttons)
