"""Problem indicator: on while the robot reports any active error / is lost."""
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from . import DOMAIN, device_info


class S8Problem(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_name = 'Problem'
    _attr_unique_id = '360_s8_problem'
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_device_info = device_info()

    def _active(self):
        return (self.coordinator.data.get('alerts') or {}).get('active') or []

    @property
    def is_on(self):
        return bool(self._active())

    @property
    def extra_state_attributes(self):
        active = self._active()
        return {'alerts': [a['message'] for a in active],
                'categories': sorted({a['category'] for a in active}),
                'codes': [f"{a['source']}:{a['code']}" for a in active]}


class S8Asleep(CoordinatorEntity, BinarySensorEntity):
    """On while the robot is dormant: it ignores remote commands until woken physically."""
    _attr_has_entity_name = True
    _attr_name = 'Asleep'
    _attr_unique_id = '360_s8_asleep'
    _attr_icon = 'mdi:sleep'
    _attr_device_info = device_info()

    @property
    def is_on(self):
        return bool((self.coordinator.data.get('status') or {}).get('asleep'))


async def async_setup_entry(hass, entry, async_add_entities):
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([S8Problem(c), S8Asleep(c)])
