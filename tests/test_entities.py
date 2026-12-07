"""Entity behaviour: gating, schedules, migrations, coordinator edge cases."""
from __future__ import annotations

import asyncio
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.s8_local.const import DOMAIN

from .conftest import FakeBridge, Response, status_payload

VACUUM = 'vacuum.360_s8_robot_vacuum'


async def _tick(hass, freezer, coordinator) -> None:
    freezer.tick(coordinator.update_interval)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_unverified_features(hass, bridge: FakeBridge, entry) -> None:
    bridge.routes['/api/status'] = status_payload(unverified_enabled=True)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call('vacuum', 'clean_spot', {'entity_id': VACUUM}, blocking=True)
    assert bridge.posts[-1][0] == '/api/command/spot'
    assert hass.states.get(VACUUM).attributes['fan_speed'] == 'standard'
    await hass.services.async_call('number', 'set_value', {
        'entity_id': 'number.360_s8_robot_vacuum_voice_volume', 'value': 3}, blocking=True)
    assert bridge.posts[-1] == ('/api/setting/volume', {'value': 3})
    assert float(hass.states.get('number.360_s8_robot_vacuum_voice_volume').state) == 5


async def test_vacuum_error_and_robot_offline(hass, loaded, bridge: FakeBridge,
                                              freezer: FrozenDateTimeFactory) -> None:
    coordinator = loaded.runtime_data.coordinator
    bridge.routes['/api/alerts'] = {'seq': 1, 'active': [
        {'source': 'error', 'code': 5, 'category': 'stuck', 'message': 'Stuck'}]}
    await _tick(hass, freezer, coordinator)
    assert hass.states.get(VACUUM).state == 'error'
    assert hass.states.get('binary_sensor.360_s8_robot_vacuum_problem').state == 'on'


async def test_optional_endpoints_and_error_body(hass, loaded, bridge: FakeBridge,
                                                 freezer: FrozenDateTimeFactory) -> None:
    coordinator = loaded.runtime_data.coordinator
    bridge.routes['/api/zones'] = 404
    bridge.routes['/api/events'] = 500
    await _tick(hass, freezer, coordinator)
    assert coordinator.last_update_success
    assert coordinator.data['zones'] is None and coordinator.data['events'] == []
    # Optional endpoint rejecting the token still means reauth.
    bridge.routes['/api/zones'] = 401
    await _tick(hass, freezer, coordinator)
    assert [f['context']['source'] for f in hass.config_entries.flow.async_progress()] == ['reauth']


async def test_post_error_without_json(hass, loaded, bridge: FakeBridge) -> None:
    bridge.post_errors['/api/command/find'] = (502, None)
    import pytest
    from homeassistant.exceptions import HomeAssistantError
    coordinator = loaded.runtime_data.coordinator
    with pytest.raises(HomeAssistantError, match='Error'):
        await coordinator.command('/api/command/find')


async def test_schedule_coordinator_keeps_last_data(hass, loaded, bridge: FakeBridge,
                                                    freezer: FrozenDateTimeFactory) -> None:
    sched = loaded.runtime_data.schedule
    before = sched.data
    bridge.routes['/api/schedule'] = 503
    await _tick(hass, freezer, sched)
    assert sched.last_update_success and sched.data == before
    bridge.routes['/api/schedule'] = TimeoutError()
    await _tick(hass, freezer, sched)
    assert sched.last_update_success and sched.data == before
    sched.data = None
    bridge.routes['/api/schedule'] = 500
    await sched.async_refresh()
    assert not sched.last_update_success
    bridge.routes['/api/schedule'] = TimeoutError()
    await sched.async_refresh()
    assert not sched.last_update_success


async def test_schedule_switches_follow_robot(hass, loaded, bridge: FakeBridge,
                                              freezer: FrozenDateTimeFactory) -> None:
    sched = loaded.runtime_data.schedule
    reg = er.async_get(hass)
    entries = [
        {'id': 'a1', 'index': 0, 'type': 'repeat', 'time': '03:00', 'days':
         ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'], 'enabled': False},
        {'id': 'b2', 'index': 1, 'type': 'once', 'at': 1900000000, 'enabled': True},
        {'id': 'c3', 'index': 2, 'type': 'repeat', 'time': '04:00', 'days': ['sun', 'sat'],
         'enabled': True},
        {'id': 'd4', 'index': 3, 'type': 'repeat', 'time': '05:00', 'days': ['mon'],
         'enabled': True}]
    sched.async_set_updated_data({'entries': entries})
    await hass.async_block_till_done()
    names = sorted(s.name for s in hass.states.async_all('switch') if 'number' in s.attributes)
    assert any('daily' in n for n in names) and any('once' in n for n in names)
    assert any('weekends' in n for n in names) and any(n.endswith('mon') for n in names)
    # Schedule b2 deleted on the robot: its switch goes away.
    sched.async_set_updated_data({'entries': [e for e in entries if e['id'] != 'b2']})
    await hass.async_block_till_done()
    assert reg.async_get_entity_id('switch', DOMAIN, '360_s8_schedule_b2') is None
    # DND entry gone from the robot: its switch is unavailable.
    dnd = er.async_get(hass).async_get_entity_id('switch', DOMAIN, '360_s8_do_not_disturb')
    assert hass.states.get(dnd).state == STATE_UNAVAILABLE


async def test_schedule_switch_gone_raises(hass, loaded, bridge: FakeBridge) -> None:
    import pytest
    from homeassistant.exceptions import ServiceValidationError
    from custom_components.s8_local.schedule import ScheduleSwitch
    ent = next(e for e in hass.data['entity_components']['switch'].entities
               if isinstance(e, ScheduleSwitch))
    loaded.runtime_data.schedule.data = {'entries': []}
    with pytest.raises(ServiceValidationError):
        await ent.async_turn_on()


async def test_slot_unique_id_migration(hass, bridge: FakeBridge, entry) -> None:
    """Pre-0.3 schedule switches (slot ids) move onto the bridge's stable ids."""
    entry.add_to_hass(hass)
    reg = er.async_get(hass)
    old = reg.async_get_or_create('switch', DOMAIN, '360_s8_schedule_0',
                                  suggested_object_id='360_s8_robot_vacuum_schedule_1')
    reg.async_get_or_create('sensor', DOMAIN, '360_s8_active_floor',
                            suggested_object_id='360_s8_robot_vacuum_active_map')
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert reg.async_get(old.entity_id).unique_id == '360_s8_schedule_a1'
    assert reg.async_get('sensor.360_s8_robot_vacuum_active_multi_story_map') is not None


async def test_select_without_active_map(hass, loaded, bridge: FakeBridge,
                                         freezer: FrozenDateTimeFactory) -> None:
    for s in bridge.routes['/api/stories']:
        s['active'] = False
    await _tick(hass, freezer, loaded.runtime_data.coordinator)
    assert hass.states.get('select.360_s8_robot_vacuum_multi_story_map').state == 'unknown'


async def test_alert_listener_resync_and_backoff(hass, loaded, bridge: FakeBridge) -> None:
    coordinator = loaded.runtime_data.coordinator
    notes = []
    hass.bus.async_listen(f'{DOMAIN}_alert', notes.append)
    await bridge.alerts_wait.put({'seq': 0, 'alerts': []})  # bridge restarted: resync
    await hass.async_block_till_done()
    await bridge.alerts_wait.put({'seq': 1, 'alerts': [
        {'source': 'notice', 'code': 1, 'category': 'other', 'message': 'Done'}]})
    await hass.async_block_till_done()
    assert notes and notes[0].data['message'] == 'Done'
    # Bridge failure inside the loop: backs off (sleep) instead of crashing.
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)
        raise asyncio.CancelledError
    with patch('custom_components.s8_local.coordinator.asyncio.sleep', fake_sleep):
        bridge.fail = True
        task = hass.async_create_task(coordinator.async_alert_listener())
        try:
            await task
        except asyncio.CancelledError:
            pass
    assert sleeps == [10]
    bridge.fail = False
