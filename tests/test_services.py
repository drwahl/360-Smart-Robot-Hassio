"""s8_local.* actions and entity actions against the fake bridge."""
from __future__ import annotations

import datetime as dt

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.s8_local.const import DOMAIN

from .conftest import ENTRY_DATA, FakeBridge

VACUUM = 'vacuum.360_s8_robot_vacuum'


async def _call(hass, service, data=None, domain=DOMAIN):
    await hass.services.async_call(domain, service, data or {}, blocking=True)


@pytest.mark.parametrize(('service', 'data', 'path', 'body'), [
    ('add_schedule', {'time': '03:00'}, '/api/schedule/add',
     {'time': '03:00', 'days': ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat']}),
    ('add_schedule', {'at': '2030-01-01 10:00:00'}, '/api/schedule/add', None),
    ('update_schedule', {'schedule': 1, 'enabled': False}, '/api/schedule/0/update',
     {'enabled': False}),
    ('delete_schedule', {'schedule': 1}, '/api/schedule/0/delete', {}),
    ('set_do_not_disturb', {'start': '22:30', 'enabled': True}, '/api/schedule/dnd',
     {'start': '22:30', 'enabled': True}),
    ('add_zone', {'type': 'no_go', 'rect': [0, 0, 100, 100]}, '/api/zones/add',
     {'type': 'no_go', 'rect': [0, 0, 100, 100]}),
    ('delete_zone', {'zone_id': 0}, '/api/zones/0/delete', {}),
    ('undo_zone_change', {}, '/api/zones/restore/7', {}),
    ('undo_zone_change', {'snapshot': 3}, '/api/zones/restore/3', {}),
    ('rename_map', {'name': 'Ground'}, '/api/stories/1600000100/name', {'name': 'Ground'}),
    ('rename_map', {'map': 'Upstairs', 'name': 'Top'}, '/api/stories/1600000200/name',
     {'name': 'Top'}),
    ('pin_map', {'map': 'Upstairs'}, '/api/stories/1600000200/pin', {}),
    ('pin_map', {'unpin': True}, '/api/stories/1600000100/unpin', {}),
    ('hide_map', {'map': 'Old', 'unhide': True}, '/api/stories/1600000300/unhide', {}),
    ('hide_map', {'map': '1600000200'}, '/api/stories/1600000200/hide', {}),
    ('restore_pinned_map', {}, '/api/stories/pinned/restore', {}),
    ('restore_pinned_map', {'map': 'Downstairs'}, '/api/stories/pinned/restore',
     {'story_id': '1600000100'}),
    ('rename_room', {'room': 'office', 'name': 'Study'}, '/api/rooms/3', {'name': 'Study'}),
    ('set_room', {'room': 3, 'suction': 'max'}, '/api/rooms/3', {'suction': 'max'}),
    ('undo_room_change', {}, '/api/rooms/restore', {}),
    ('undo_room_change', {'snapshot': 2}, '/api/rooms/restore/2', {}),
    ('clean_area', {'rects': [1, 2, 3, 4]}, '/api/clean_areas', {'rects': [[1, 2, 3, 4]]}),
    ('clean_area', {'rects': [[1, 2, 3, 4]]}, '/api/clean_areas', {'rects': [[1, 2, 3, 4]]}),
])
async def test_service_posts(hass, loaded, bridge: FakeBridge, service, data, path, body) -> None:
    await _call(hass, service, data)
    assert bridge.posts[-1][0] == path
    if body is not None:
        assert bridge.posts[-1][1] == body


async def test_service_targets_entry_id(hass, loaded, bridge: FakeBridge) -> None:
    await _call(hass, 'delete_zone', {'zone_id': 0, 'config_entry_id': loaded.entry_id})
    assert bridge.posts[-1][0] == '/api/zones/0/delete'


@pytest.mark.parametrize(('service', 'data'), [
    ('add_schedule', {}),
    ('add_schedule', {'time': '03:00', 'at': '2030-01-01 10:00:00'}),
    ('update_schedule', {'schedule': 5}),
    ('rename_map', {'map': 'nope', 'name': 'x'}),
    ('pin_map', {'map': 'nope'}),
    ('rename_room', {'room': 'Kitchen', 'name': 'x'}),
    ('set_room', {'room': 3}),
    ('delete_zone', {'zone_id': 0, 'config_entry_id': 'missing'}),
])
async def test_service_validation_errors(hass, loaded, bridge: FakeBridge, service, data) -> None:
    with pytest.raises(ServiceValidationError):
        await _call(hass, service, data)
    assert not bridge.posts


async def test_undo_without_snapshots(hass, loaded, bridge: FakeBridge) -> None:
    loaded.runtime_data.coordinator.data['zones'] = {'zones': [], 'snapshots': []}
    with pytest.raises(ServiceValidationError):
        await _call(hass, 'undo_zone_change')


async def test_bridge_refusal_is_homeassistant_error(hass, loaded, bridge: FakeBridge) -> None:
    bridge.post_errors['/api/zones/add'] = (409, 'robot is asleep')
    with pytest.raises(HomeAssistantError, match='robot is asleep'):
        await _call(hass, 'add_zone', {'type': 'wall', 'points': [[0, 0], [1, 1]]})
    bridge.post_errors['/api/schedule/add'] = (503, 'robot offline')
    with pytest.raises(HomeAssistantError, match='robot offline'):
        await _call(hass, 'add_schedule', {'time': '03:00'})


async def test_bridge_down_is_homeassistant_error(hass, loaded, bridge: FakeBridge) -> None:
    bridge.fail = True
    with pytest.raises(HomeAssistantError, match='unreachable'):
        await _call(hass, 'clean_area', {'rects': [1, 2, 3, 4]})


async def test_services_without_loaded_entry(hass, loaded, bridge: FakeBridge) -> None:
    await hass.config_entries.async_unload(loaded.entry_id)
    with pytest.raises(ServiceValidationError, match='not set up'):
        await _call(hass, 'delete_zone', {'zone_id': 0})
    with pytest.raises(ServiceValidationError, match='not loaded'):
        await _call(hass, 'delete_zone', {'zone_id': 0, 'config_entry_id': loaded.entry_id})


async def test_two_entries_need_target(hass, loaded, bridge: FakeBridge) -> None:
    other = MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA), unique_id='other')
    other.add_to_hass(hass)
    other.mock_state(hass, ConfigEntryState.LOADED)
    other.runtime_data = loaded.runtime_data
    with pytest.raises(ServiceValidationError, match='config_entry_id'):
        await _call(hass, 'delete_zone', {'zone_id': 0})


# ---- entity actions ----

async def test_vacuum_actions(hass, loaded, bridge: FakeBridge) -> None:
    for service, path in (('start', '/api/command/start'), ('pause', '/api/command/pause'),
                          ('stop', '/api/command/pause'), ('return_to_base', '/api/command/dock')):
        await _call(hass, service, {'entity_id': VACUUM}, domain='vacuum')
        assert bridge.posts[-1][0] == path
    await _call(hass, 'send_command', {'entity_id': VACUUM, 'command': 'setting:led',
                                       'params': {'value': True}}, domain='vacuum')
    assert bridge.posts[-1] == ('/api/setting/led', {'value': True})
    await _call(hass, 'send_command', {'entity_id': VACUUM, 'command': 'find'}, domain='vacuum')
    assert bridge.posts[-1][0] == '/api/command/find'
    # Spot clean is unverified on the S8: not offered unless the bridge enables it.
    from homeassistant.exceptions import ServiceNotSupported
    with pytest.raises(ServiceNotSupported):
        await _call(hass, 'clean_spot', {'entity_id': VACUUM}, domain='vacuum')


async def test_vacuum_refusal(hass, loaded, bridge: FakeBridge) -> None:
    bridge.post_errors['/api/command/start'] = (409, 'robot is not on the dock or its saved map')
    with pytest.raises(HomeAssistantError, match='saved map'):
        await _call(hass, 'start', {'entity_id': VACUUM}, domain='vacuum')


async def test_vacuum_segments_and_fan(hass, loaded, bridge: FakeBridge) -> None:
    from custom_components.s8_local.vacuum import S8Vacuum
    ent = next(e for e in hass.data['entity_components']['vacuum'].entities
               if isinstance(e, S8Vacuum))
    segments = await ent.async_get_segments()
    assert [(s.id, s.name) for s in segments] == [('3', 'Office')]
    await ent.async_clean_segments(['3'])
    assert bridge.posts[-1] == ('/api/command/rooms', {'rooms': [3]})
    with pytest.raises(ServiceValidationError):
        await ent.async_clean_segments(['x'])
    await ent.async_set_fan_speed('max')
    assert bridge.posts[-1] == ('/api/setting/suction', {'value': 'max'})
    with pytest.raises(ServiceValidationError):
        await ent.async_set_fan_speed('turbo')
    bridge.fail = True
    with pytest.raises(HomeAssistantError):
        await ent.async_get_segments()


async def test_switches_buttons_select_number(hass, loaded, bridge: FakeBridge) -> None:
    await _call(hass, 'turn_off', {'entity_id': 'switch.360_s8_robot_vacuum_carpet_boost'},
                domain='switch')
    assert bridge.posts[-1] == ('/api/setting/auto_boost', {'value': False})
    await _call(hass, 'press', {'entity_id': 'button.360_s8_robot_vacuum_reset_filter_counter'},
                domain='button')
    assert bridge.posts[-1][0] == '/api/materials/filter/reset'
    await _call(hass, 'select_option', {'entity_id': 'select.360_s8_robot_vacuum_multi_story_map',
                                        'option': 'Upstairs'}, domain='select')
    assert bridge.posts[-1][0] == '/api/stories/1600000200/restore'
    with pytest.raises(ServiceValidationError):
        await _call(hass, 'select_option', {'entity_id': 'select.360_s8_robot_vacuum_multi_story_map',
                                            'option': 'Nope'}, domain='select')
    bridge.post_errors['/api/stories/1600000200/restore'] = (409, 'not docked')
    with pytest.raises(HomeAssistantError, match='not docked'):
        await _call(hass, 'select_option', {'entity_id': 'select.360_s8_robot_vacuum_multi_story_map',
                                            'option': 'Upstairs'}, domain='select')


async def test_schedule_and_dnd_switches(hass, loaded, bridge: FakeBridge) -> None:
    sched = [s for s in hass.states.async_all('switch') if 'number' in s.attributes]
    assert len(sched) == 1 and sched[0].state == 'on'
    await _call(hass, 'turn_off', {'entity_id': sched[0].entity_id}, domain='switch')
    assert bridge.posts[-1] == ('/api/schedule/0/update', {'enabled': False})
    dnd = [s for s in hass.states.async_all('switch') if s.attributes.get('type') == 'do_not_disturb']
    await _call(hass, 'turn_off', {'entity_id': dnd[0].entity_id}, domain='switch')
    assert bridge.posts[-1] == ('/api/schedule/dnd', {'enabled': False})


async def test_auto_wake_switch_persists_option(hass, loaded, bridge: FakeBridge) -> None:
    await _call(hass, 'turn_on', {'entity_id': 'switch.360_s8_robot_vacuum_auto_wake'},
                domain='switch')
    assert loaded.options['auto_wake'] is True
    await _call(hass, 'delete_zone', {'zone_id': 0})
    assert bridge.posts[-1][1] == {'auto_wake': True}


async def test_entity_names_and_unique_ids_unchanged(hass, loaded) -> None:
    """Dashboards/blueprints depend on these entity_id suffixes and unique_ids."""
    from homeassistant.helpers import entity_registry as er
    reg = er.async_get(hass)
    expected = {
        'vacuum.360_s8_robot_vacuum': '360_s8_vacuum',
        'sensor.360_s8_robot_vacuum_battery': '360_s8_battery',
        'sensor.360_s8_robot_vacuum_filter_remaining': '360_s8_filter_remaining',
        'sensor.360_s8_robot_vacuum_last_clean': '360_s8_last_clean',
        'sensor.360_s8_robot_vacuum_restricted_zones': '360_s8_zones',
        'binary_sensor.360_s8_robot_vacuum_problem': '360_s8_problem',
        'camera.360_s8_robot_vacuum_map': '360_s8_map',
        'select.360_s8_robot_vacuum_multi_story_map': '360_s8_multi_story_map',
        'switch.360_s8_robot_vacuum_auto_wake': '360_s8_auto_wake',
        'number.360_s8_robot_vacuum_voice_volume': '360_s8_setting_volume',
    }
    for entity_id, uid in expected.items():
        assert reg.async_get(entity_id).unique_id == uid, entity_id


async def test_alert_listener_fires_events(hass, loaded, bridge: FakeBridge) -> None:
    events = []
    hass.bus.async_listen(f'{DOMAIN}_alert', events.append)
    await bridge.alerts_wait.put({'seq': 2, 'alerts': [
        {'source': 'error', 'code': 5, 'category': 'stuck', 'message': 'Robot stuck'}]})
    await hass.async_block_till_done()
    for _ in range(5):
        if events:
            break
        await hass.async_block_till_done()
    assert events and events[0].data['category'] == 'stuck'


async def test_camera_image(hass, loaded, bridge: FakeBridge) -> None:
    from homeassistant.components.camera import async_get_image
    image = await async_get_image(hass, 'camera.360_s8_robot_vacuum_map')
    assert image.content == b'\x89PNG fake'


async def test_last_clean_timestamp(hass, loaded) -> None:
    state = hass.states.get('sensor.360_s8_robot_vacuum_last_clean')
    assert state.state == dt.datetime.fromtimestamp(1700000000, dt.UTC).isoformat()
