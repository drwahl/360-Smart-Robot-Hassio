"""Diagnostics for the 360 S8 Local integration (Settings → Devices → Download diagnostics).

Secrets and identifiers are redacted: the bridge token, the robot's serial number and anything
derived from it (cleanId / story ids embed the serial), map ids and push keys.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_TOKEN
from homeassistant.core import HomeAssistant

from .coordinator import S8ConfigEntry

TO_REDACT = {
    CONF_TOKEN, 'Authorization',
    # robot identity: serial number and the ids built from it ('<serial>-<unix time>')
    'sn', 'serial', 'serial_number', 'cleanId', 'clean_id', 'story_id', 'active_story',
    'target', 'previous', 'restore_target', 'pinned_map',
    # map ids
    'mapId', 'map_id', 'active_map',
    # push / cloud credentials and signed download links
    'pushKey', 'push_key', 'pushkey', 'key', 'sid', 'qid', 'url', 'md5',
}


async def async_get_config_entry_diagnostics(hass: HomeAssistant,
                                             entry: S8ConfigEntry) -> dict[str, Any]:
    """Config entry (token redacted) and the latest bridge and schedule data."""
    data = entry.runtime_data
    return {
        'entry': {'data': async_redact_data(dict(entry.data), TO_REDACT),
                  'options': dict(entry.options), 'unique_id': entry.unique_id},
        'bridge': {'last_update_success': data.coordinator.last_update_success,
                   'auto_wake': data.coordinator.auto_wake,
                   'data': async_redact_data(data.coordinator.data or {}, TO_REDACT)},
        'schedule': {'last_update_success': data.schedule.last_update_success,
                     'data': async_redact_data(data.schedule.data or {}, TO_REDACT)},
    }
