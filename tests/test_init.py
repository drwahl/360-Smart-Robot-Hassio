"""Setup, unload and availability of the s8_local integration."""
from __future__ import annotations

import logging

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.s8_local.const import DOMAIN

from .conftest import FakeBridge

VACUUM = 'vacuum.360_s8_robot_vacuum'
BATTERY = 'sensor.360_s8_robot_vacuum_battery'


async def test_setup_and_unload(hass, loaded, bridge: FakeBridge) -> None:
    assert loaded.state is ConfigEntryState.LOADED
    assert loaded.runtime_data.coordinator.data['status']['status']['elec'] == 87
    assert hass.states.get(BATTERY).state == '87'
    assert hass.states.get(VACUUM).state == 'docked'
    assert hass.services.has_service(DOMAIN, 'add_schedule')

    assert await hass.config_entries.async_unload(loaded.entry_id)
    await hass.async_block_till_done()
    assert loaded.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get(BATTERY).state == STATE_UNAVAILABLE
    # Actions stay registered (action-setup) but refuse to run without a loaded entry.
    assert hass.services.has_service(DOMAIN, 'add_schedule')


async def test_setup_retry_when_bridge_down(hass, bridge: FakeBridge, entry) -> None:
    bridge.fail = True
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_retry_on_server_error(hass, bridge: FakeBridge, entry) -> None:
    bridge.status_code = 500
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_auth_failed_starts_reauth(hass, bridge: FakeBridge, entry) -> None:
    bridge.status_code = 401
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f['context']['source'] for f in flows] == ['reauth']


async def test_unavailable_and_recovery_logged_once(hass, loaded, bridge: FakeBridge,
                                                    freezer: FrozenDateTimeFactory,
                                                    caplog) -> None:
    coordinator = loaded.runtime_data.coordinator
    caplog.set_level(logging.INFO)
    bridge.fail = True
    for _ in range(3):
        freezer.tick(coordinator.update_interval)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(BATTERY).state == STATE_UNAVAILABLE
    assert caplog.text.count('Error fetching 360 S8 local data') == 1

    bridge.fail = False
    freezer.tick(coordinator.update_interval)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(BATTERY).state == '87'
    assert caplog.text.count('Fetching 360 S8 local data recovered') == 1


async def test_token_revoked_while_running_starts_reauth(hass, loaded, bridge: FakeBridge,
                                                         freezer: FrozenDateTimeFactory) -> None:
    bridge.status_code = 403
    freezer.tick(loaded.runtime_data.coordinator.update_interval)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f['context']['source'] for f in flows] == ['reauth']


async def test_robot_link_logged_once_each_way(hass, loaded, bridge: FakeBridge,
                                               freezer: FrozenDateTimeFactory, caplog) -> None:
    from .conftest import status_payload
    coordinator = loaded.runtime_data.coordinator
    caplog.set_level(logging.INFO)
    bridge.routes['/api/status'] = status_payload(link={'robot_connected': False})
    for _ in range(2):
        freezer.tick(coordinator.update_interval)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(VACUUM).state == STATE_UNAVAILABLE
    assert caplog.text.count('not connected to the bridge') == 1
    bridge.routes['/api/status'] = status_payload()
    freezer.tick(coordinator.update_interval)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(VACUUM).state == 'docked'
    assert caplog.text.count('connected to the bridge again') == 1


async def test_yaml_import(hass, bridge: FakeBridge) -> None:
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: {'host': '192.0.2.10',
                                                                 'token': 'test-token'}})
    await hass.async_block_till_done()
    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1 and entries[0].state is ConfigEntryState.LOADED
    # Deprecated YAML -> repair issue asking the user to remove the block.
    from homeassistant.helpers import issue_registry as ir
    issue = ir.async_get(hass).async_get_issue(DOMAIN, 'deprecated_yaml')
    assert issue is not None and issue.translation_key == 'deprecated_yaml'
    assert issue.severity is ir.IssueSeverity.WARNING and not issue.is_fixable


async def test_no_yaml_no_issue(hass, loaded) -> None:
    from homeassistant.helpers import issue_registry as ir
    assert ir.async_get(hass).async_get_issue(DOMAIN, 'deprecated_yaml') is None


async def test_device_info(hass, bridge: FakeBridge, entry) -> None:
    """One device per robot: manufacturer, model and the serial from the map's cleanId."""
    from homeassistant.helpers import device_registry as dr

    from custom_components.s8_local.const import DEVICE_IDENTIFIER
    from custom_components.s8_local.entity import robot_serial

    from .conftest import status_payload
    st = status_payload()
    st['status'] = {**st['status'], 'cleanId': '360TY000000000000-1600000100'}
    bridge.routes['/api/status'] = st
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    [device] = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert (DOMAIN, DEVICE_IDENTIFIER) in device.identifiers
    assert (device.manufacturer, device.model, device.serial_number) == (
        '360', 'S8', '360TY000000000000')
    assert device.name == '360 S8 robot vacuum'
    assert robot_serial(None) is None
    assert robot_serial({'status': {'status': {'cleanId': '../x-1'}}}) is None
