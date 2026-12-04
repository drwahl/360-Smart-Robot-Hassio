"""Robot settings as switches (LED, carpet boost, ...). Commands are sent through the bridge.

All settings except auto boost are unverified on the S8, so they only appear when the
bridge has S8_ENABLE_UNVERIFIED=true. State comes from the robot's status report where the
S8 reports the field; otherwise the switch is assumed-state.
"""
import aiohttp
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from . import DOMAIN

# key, name, status field (None = not reported by the S8 status), verified on S8
SWITCHES = [
    ('auto_boost', 'Carpet boost', 'autoBoost', True),
    ('led', 'Status LED', 'led', False),
    ('soft_along_wall', 'Gentle edge cleaning', 'soft', False),
    ('carpet_depth_clean', 'Carpet deep clean', None, False),
    ('carpet_auto_recognize', 'Carpet recognition', None, False),
    ('kitchen_last', 'Clean kitchen/bathroom last', None, False),
    ('hallway_double', 'Clean hallways twice', None, False),
]


class S8Switch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, '360_s8')}, name='360 S8 robot vacuum', manufacturer='360')

    def __init__(self, coordinator, key, name, field, verified):
        super().__init__(coordinator)
        self.key, self.field, self.verified = key, field, verified
        self._attr_name = name
        self._attr_unique_id = f'360_s8_setting_{key}'
        self._attr_assumed_state = field is None
        self._assumed = None

    def _status(self):
        return self.coordinator.data.get('status') or {}

    @property
    def available(self):
        s = self._status()
        return super().available and s.get('commands_enabled', False) and \
            (self.verified or s.get('unverified_enabled', False))

    @property
    def is_on(self):
        if self.field is None: return self._assumed
        v = (self._status().get('status') or {}).get(self.field)
        return None if v is None else bool(v)

    async def _set(self, value):
        try:
            await self.coordinator.post(f'/api/setting/{self.key}', {'value': value})
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8: {exc.message}') from exc
        self._assumed = value
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs): await self._set(True)
    async def async_turn_off(self, **kwargs): await self._set(False)


class AutoWakeSwitch(SwitchEntity):
    """Feature flag: wake a dormant robot (start, then pause: it may move briefly) before
    settings or schedule changes, instead of failing with 'robot is asleep'."""
    _attr_has_entity_name = True
    _attr_name = 'Auto-wake'
    _attr_unique_id = '360_s8_auto_wake'
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = 'mdi:alarm'
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, '360_s8')}, name='360 S8 robot vacuum', manufacturer='360')

    def __init__(self, entry, coordinator):
        self.entry, self.coordinator = entry, coordinator

    @property
    def is_on(self): return self.coordinator.auto_wake

    @property
    def extra_state_attributes(self):
        return {'note': 'When on, the robot is woken (start then pause; it may move briefly) '
                        'before settings or schedule changes while it is asleep.'}

    async def _set(self, on):
        from . import CONF_AUTO_WAKE
        self.coordinator.auto_wake = on
        # Persist without reloading the integration.
        self.hass.config_entries.async_update_entry(self.entry, options={**self.entry.options, CONF_AUTO_WAKE: on})
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs): await self._set(True)
    async def async_turn_off(self, **kwargs): await self._set(False)


async def async_setup_entry(hass, entry, async_add_entities):
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([S8Switch(c, *s) for s in SWITCHES] + [AutoWakeSwitch(entry, c)])
    from .schedule import setup_dynamic
    sched = hass.data[DOMAIN][f'{entry.entry_id}_schedule']
    entry.async_on_unload(setup_dynamic(sched, async_add_entities))
