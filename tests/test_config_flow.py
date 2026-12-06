"""Config flow: user, errors, Supervisor discovery (+confirm, takeover), YAML import, reauth."""
from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_HASSIO, SOURCE_IMPORT, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.s8_local.const import DOMAIN
from custom_components.s8_local.setup_helpers import ADDON_UNIQUE_ID

from .conftest import ENTRY_DATA, HOST, PORT, TOKEN, FakeBridge


@pytest.fixture(autouse=True)
def no_setup():
    with patch('custom_components.s8_local.async_setup_entry', return_value=True) as m:
        yield m


def _discovery(**config) -> HassioServiceInfo:
    cfg = {'host': HOST, 'port': PORT, 'token': TOKEN, 'addon': '360 S8 Local'}
    cfg.update(config)
    return HassioServiceInfo(config=cfg, name='360 S8 Local', slug='s8_local', uuid='1234')


async def test_user_flow(hass, bridge: FakeBridge) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={'source': SOURCE_USER})
    assert result['type'] is FlowResultType.FORM and result['errors'] == {}
    result = await hass.config_entries.flow.async_configure(
        result['flow_id'], {'host': f' {HOST} ', 'port': PORT, 'token': TOKEN})
    assert result['type'] is FlowResultType.CREATE_ENTRY
    assert result['data'] == ENTRY_DATA
    assert result['result'].unique_id == HOST


async def test_user_flow_custom_port_unique_id(hass, aioclient_mock) -> None:
    aioclient_mock.get(f'http://{HOST}:9000/api/status', json={})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={'source': SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result['flow_id'], {'host': HOST, 'port': 9000, 'token': TOKEN})
    assert result['type'] is FlowResultType.CREATE_ENTRY
    assert result['result'].unique_id == f'{HOST}:9000'


@pytest.mark.parametrize(('setup', 'error'), [
    ({'fail': True}, 'cannot_connect'),
    ({'status_code': 500}, 'cannot_connect'),
    ({'status_code': 401}, 'invalid_auth'),
    ({'status_code': 403}, 'invalid_auth'),
])
async def test_user_flow_errors_then_recover(hass, bridge: FakeBridge, setup, error) -> None:
    for k, v in setup.items():
        setattr(bridge, k, v)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={'source': SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result['flow_id'], {'host': HOST, 'port': PORT, 'token': TOKEN})
    assert result['type'] is FlowResultType.FORM and result['errors'] == {'base': error}
    bridge.fail, bridge.status_code = False, None
    result = await hass.config_entries.flow.async_configure(
        result['flow_id'], {'host': HOST, 'port': PORT, 'token': TOKEN})
    assert result['type'] is FlowResultType.CREATE_ENTRY


async def test_user_flow_already_configured(hass, bridge: FakeBridge, entry) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={'source': SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result['flow_id'], {'host': HOST, 'port': PORT, 'token': TOKEN})
    assert result['type'] is FlowResultType.ABORT and result['reason'] == 'already_configured'


async def test_hassio_discovery_confirm(hass, bridge: FakeBridge) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={'source': SOURCE_HASSIO}, data=_discovery())
    assert result['type'] is FlowResultType.FORM and result['step_id'] == 'hassio_confirm'
    assert result['description_placeholders'] == {'addon': '360 S8 Local'}
    result = await hass.config_entries.flow.async_configure(result['flow_id'], {})
    assert result['type'] is FlowResultType.CREATE_ENTRY
    assert result['data'] == ENTRY_DATA
    assert result['result'].unique_id == ADDON_UNIQUE_ID


async def test_hassio_discovery_confirm_errors(hass, bridge: FakeBridge) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={'source': SOURCE_HASSIO}, data=_discovery())
    bridge.fail = True
    result = await hass.config_entries.flow.async_configure(result['flow_id'], {})
    assert result['type'] is FlowResultType.FORM and result['errors'] == {'base': 'cannot_connect'}
    bridge.fail, bridge.status_code = False, 401
    result = await hass.config_entries.flow.async_configure(result['flow_id'], {})
    assert result['errors'] == {'base': 'invalid_auth'}


async def test_hassio_discovery_invalid(hass) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={'source': SOURCE_HASSIO}, data=_discovery(token=''))
    assert result['type'] is FlowResultType.ABORT and result['reason'] == 'invalid_discovery_info'


async def test_hassio_takes_over_manual_entry(hass, entry) -> None:
    """A manual entry for the same bridge gets the add-on's token and unique_id, then reloads."""
    entry.add_to_hass(hass)
    with patch.object(hass.config_entries, 'async_reload') as reload:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={'source': SOURCE_HASSIO}, data=_discovery(token='new-token'))
        await hass.async_block_till_done()
    assert result['type'] is FlowResultType.ABORT and result['reason'] == 'already_configured'
    assert entry.unique_id == ADDON_UNIQUE_ID
    assert entry.data['token'] == 'new-token'
    reload.assert_called_once_with(entry.entry_id)


async def test_hassio_existing_addon_entry_unchanged(hass) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA), unique_id=ADDON_UNIQUE_ID)
    entry.add_to_hass(hass)
    with patch.object(hass.config_entries, 'async_reload') as reload:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={'source': SOURCE_HASSIO}, data=_discovery())
    assert result['reason'] == 'already_configured'
    reload.assert_not_called()


async def test_hassio_ignored_entry_updated(hass) -> None:
    """An ignored add-on entry: discovery aborts and keeps the data current."""
    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=ADDON_UNIQUE_ID, source='ignore')
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={'source': SOURCE_HASSIO}, data=_discovery())
    assert result['type'] is FlowResultType.ABORT and result['reason'] == 'already_configured'


async def test_import(hass) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={'source': SOURCE_IMPORT}, data={'host': HOST, 'token': TOKEN})
    assert result['type'] is FlowResultType.CREATE_ENTRY
    assert result['result'].unique_id == HOST


async def test_import_aborts_when_entry_exists(hass) -> None:
    MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA), unique_id=ADDON_UNIQUE_ID).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={'source': SOURCE_IMPORT}, data={'host': '192.0.2.99', 'token': TOKEN})
    assert result['type'] is FlowResultType.ABORT and result['reason'] == 'already_configured'


async def test_import_aborts_on_ignored_same_host(hass) -> None:
    MockConfigEntry(domain=DOMAIN, data={}, unique_id=HOST, source='ignore').add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={'source': SOURCE_IMPORT}, data={'host': HOST, 'token': TOKEN})
    assert result['type'] is FlowResultType.ABORT and result['reason'] == 'already_configured'


async def test_reauth(hass, bridge: FakeBridge, entry) -> None:
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result['type'] is FlowResultType.FORM and result['step_id'] == 'reauth_confirm'
    assert result['description_placeholders']['host'] == f'http://{HOST}:{PORT}'

    bridge.status_code = 401
    result = await hass.config_entries.flow.async_configure(result['flow_id'], {'token': 'bad'})
    assert result['errors'] == {'base': 'invalid_auth'}
    bridge.status_code, bridge.fail = None, True
    result = await hass.config_entries.flow.async_configure(result['flow_id'], {'token': 'x'})
    assert result['errors'] == {'base': 'cannot_connect'}

    bridge.fail = False
    result = await hass.config_entries.flow.async_configure(result['flow_id'],
                                                            {'token': ' new-token '})
    assert result['type'] is FlowResultType.ABORT and result['reason'] == 'reauth_successful'
    assert entry.data['token'] == 'new-token'
