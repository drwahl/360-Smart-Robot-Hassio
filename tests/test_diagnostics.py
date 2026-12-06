"""Config entry diagnostics: useful data, secrets and robot identifiers redacted."""
from __future__ import annotations

import json

from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry)

from .conftest import TOKEN, FakeBridge, status_payload

SERIAL = '360TY000000000000'


async def test_diagnostics_redacted(hass, hass_client, bridge: FakeBridge, entry) -> None:
    st = status_payload(active_map=12, pinned_map=f'{SERIAL}-1600000100',
                        map_restore={'state': 'sent', 'target': f'{SERIAL}-1600000200',
                                     'previous': f'{SERIAL}-1600000100'})
    st['status'] = {**st['status'], 'cleanId': f'{SERIAL}-1600000100', 'mapId': 12}
    st['active_story'] = f'{SERIAL}-1600000100'
    bridge.routes['/api/status'] = st
    bridge.routes['/api/stories'] = [{'story_id': f'{SERIAL}-1600000100', 'name': 'Downstairs',
                                      'active': True, 'visible': True, 'map_id': 12}]
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    text = json.dumps(diag)
    assert TOKEN not in text
    assert SERIAL not in text
    assert '"mapId": 12' not in text and '"active_map": 12' not in text
    assert diag['entry']['data']['token'] == '**REDACTED**'
    assert diag['entry']['data']['host'] == '192.0.2.10'
    bridge_data = diag['bridge']['data']
    assert bridge_data['status']['status']['elec'] == 87
    assert bridge_data['status']['status']['cleanId'] == '**REDACTED**'
    assert bridge_data['stories'][0]['name'] == 'Downstairs'
    assert diag['bridge']['last_update_success'] is True
    assert diag['schedule']['data']['entries'][0]['time'] == '03:00'
