"""Home Assistant integration for the S8 local bridge.

The bridge stores maps/history itself; this integration never talks to the vendor
cloud. Robot commands go through the bridge and are opt-in there.
"""
from __future__ import annotations

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .const import CONF_AUTO_WAKE, CONF_TOKEN, DOMAIN, LOGGER
from .coordinator import AUTH_FAILED, S8ConfigEntry, S8Coordinator, S8Data, ScheduleCoordinator
from .setup_helpers import entry_port

PLATFORMS = [Platform.SENSOR, Platform.CAMERA, Platform.SELECT, Platform.BINARY_SENSOR,
             Platform.VACUUM, Platform.SWITCH, Platform.NUMBER, Platform.BUTTON]
CONFIG_SCHEMA = vol.Schema({
    DOMAIN: vol.Schema({vol.Required(CONF_HOST): cv.string, vol.Required(CONF_TOKEN): cv.string})
}, extra=vol.ALLOW_EXTRA)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions (once) and import the deprecated YAML block."""
    from .services import async_setup_services
    async_setup_services(hass)
    if DOMAIN in config:
        LOGGER.warning('The `s8_local:` block in configuration.yaml is deprecated and ignored '
                       'once the integration is set up in the UI (add-on discovery); remove it.')
        # Repair issue: the user removes the block (it re-appears on every start while present).
        ir.async_create_issue(hass, DOMAIN, 'deprecated_yaml', is_fixable=False,
                              is_persistent=False, severity=ir.IssueSeverity.WARNING,
                              translation_key='deprecated_yaml',
                              learn_more_url='https://github.com/drwahl/360-Smart-Robot-Hassio'
                                             '#3-home-assistant')
        hass.async_create_task(hass.config_entries.flow.async_init(
            DOMAIN, context={'source': SOURCE_IMPORT}, data=dict(config[DOMAIN])))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: S8ConfigEntry) -> bool:
    coordinator = S8Coordinator(hass, entry, entry.data[CONF_HOST], entry.data[CONF_TOKEN],
                                auto_wake=entry.options.get(CONF_AUTO_WAKE, False),
                                port=entry_port(entry.data))
    # Test before setup: bridge unreachable -> retry later; token rejected -> reauth.
    try:
        await coordinator.get('/api/status')
    except aiohttp.ClientResponseError as exc:
        if exc.status in AUTH_FAILED:
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key='auth_failed',
                                        translation_placeholders={'status': str(exc.status)}) from exc
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key='bridge_http_error',
                                  translation_placeholders={'status': str(exc.status)}) from exc
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key='cannot_connect',
                                  translation_placeholders={'url': coordinator.base,
                                                            'error': str(exc)}) from exc
    await coordinator.async_config_entry_first_refresh()
    schedule = ScheduleCoordinator(hass, entry, coordinator)
    await schedule.async_refresh()  # don't fail setup if the robot is briefly offline
    entry.runtime_data = S8Data(coordinator=coordinator, schedule=schedule)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, coordinator.async_alert_listener(), f'{DOMAIN}_alerts')
    from .card import async_setup_card
    await async_setup_card(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: S8ConfigEntry) -> bool:
    """Unload platforms; the alert listener task and coordinator refreshes stop with the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
