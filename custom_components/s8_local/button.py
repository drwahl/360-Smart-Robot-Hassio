"""Consumable reset buttons (local baseline) and quick actions."""
from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from .coordinator import S8ConfigEntry, S8Coordinator
from .entity import S8Entity
from .rules import ACTION_BUTTONS, command_available

PARALLEL_UPDATES = 1  # one bridge request at a time
CONSUMABLES = {'filter': 'Filter', 'mainBrush': 'Main brush', 'sideBrush': 'Side brush', 'sensor': 'Sensors'}


class S8Button(S8Entity[S8Coordinator], ButtonEntity):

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
        return command_available(s, self.needs_commands, self.unverified) and super().available

    async def async_press(self):
        await self.coordinator.command(self.path, {})


async def async_setup_entry(hass, entry: S8ConfigEntry, async_add_entities):
    c = entry.runtime_data.coordinator
    buttons = [S8Button(c, f'reset_{k}', f'Reset {v.lower()} counter', f'/api/materials/{k}/reset',
                        category=EntityCategory.CONFIG, icon='mdi:restore') for k, v in CONSUMABLES.items()]
    # Unverified actions (edge, spot, find, restart) stay unavailable unless the bridge runs
    # with S8_ENABLE_COMMANDS=true and S8_ENABLE_UNVERIFIED=true.
    buttons += [S8Button(c, key, name, path, needs_commands=True, unverified=unverified, icon=icon,
                         category=EntityCategory.CONFIG if config else None)
                for key, (name, path, unverified, icon, config) in ACTION_BUTTONS.items()]
    async_add_entities(buttons)
