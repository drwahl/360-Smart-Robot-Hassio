"""Map card backend: websocket commands and the authenticated floor image view."""
from __future__ import annotations

import pytest

from .conftest import FakeBridge


@pytest.fixture
def no_card():
    """Override the conftest patch: these tests exercise the real card setup."""
    yield


async def _ws(hass_ws_client, hass, msg):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(msg)
    return await client.receive_json()


async def test_ws_card(hass, loaded, bridge: FakeBridge, hass_ws_client) -> None:
    bridge.routes['/api/card'] = {'rooms': []}
    res = await _ws(hass_ws_client, hass, {'type': 's8_local/card'})
    assert res['success'] and res['result'] == {'rooms': [], 'asleep': False, 'auto_wake': False}
    bridge.fail = True
    res = await _ws(hass_ws_client, hass, {'type': 's8_local/card'})
    assert not res['success'] and res['error']['code'] == 'unavailable'


@pytest.mark.parametrize(('msg', 'path'), [
    ({'action': 'add', 'zone_type': 'no_go', 'points': [[0, 0], [1, 1]], 'label': 'Rug'},
     '/api/zones/add'),
    ({'action': 'delete', 'zone_id': 0}, '/api/zones/0/delete'),
    ({'action': 'label', 'zone_id': 0, 'label': 'x'}, '/api/zones/0/label'),
    ({'action': 'restore', 'snapshot': 7}, '/api/zones/restore/7'),
])
async def test_ws_zone(hass, loaded, bridge: FakeBridge, hass_ws_client, msg, path) -> None:
    res = await _ws(hass_ws_client, hass, {'type': 's8_local/zone', **msg})
    assert res['success'], res
    assert bridge.posts[-1][0] == path


async def test_ws_zone_errors(hass, loaded, bridge: FakeBridge, hass_ws_client) -> None:
    bridge.post_errors['/api/zones/0/delete'] = (409, 'asleep')
    res = await _ws(hass_ws_client, hass, {'type': 's8_local/zone', 'action': 'delete',
                                           'zone_id': 0})
    assert res['error'] == {'code': 'robot_error', 'message': 'asleep'}
    res = await _ws(hass_ws_client, hass, {'type': 's8_local/zone', 'action': 'add'})
    assert res['error']['code'] == 'failed'  # missing zone_type


async def test_ws_clean(hass, loaded, bridge: FakeBridge, hass_ws_client) -> None:
    res = await _ws(hass_ws_client, hass, {'type': 's8_local/clean_rooms', 'rooms': [3]})
    assert res['success'] and bridge.posts[-1] == ('/api/command/rooms', {'rooms': [3]})
    res = await _ws(hass_ws_client, hass, {'type': 's8_local/clean_areas', 'rects': [[1, 2, 3, 4]]})
    assert res['success'] and bridge.posts[-1] == ('/api/clean_areas', {'rects': [[1, 2, 3, 4]]})
    bridge.post_errors['/api/clean_areas'] = (409, 'not docked')
    bridge.post_errors['/api/command/rooms'] = (409, 'not docked')
    for msg in ({'type': 's8_local/clean_rooms', 'rooms': [3]},
                {'type': 's8_local/clean_areas', 'rects': [[1, 2, 3, 4]]}):
        res = await _ws(hass_ws_client, hass, msg)
        assert res['error']['code'] == 'robot_error'
    bridge.fail = True
    for msg in ({'type': 's8_local/clean_rooms', 'rooms': [3]},
                {'type': 's8_local/clean_areas', 'rects': [[1, 2, 3, 4]]}):
        res = await _ws(hass_ws_client, hass, msg)
        assert res['error']['code'] == 'failed'


async def test_floor_view(hass, loaded, bridge: FakeBridge, hass_client) -> None:
    bridge.routes['/api/card/floor.png'] = b'\x89PNG floor'
    client = await hass_client()
    resp = await client.get('/api/s8_local/floor.png')
    assert resp.status == 200 and await resp.read() == b'\x89PNG floor'
    bridge.fail = True
    resp = await client.get('/api/s8_local/floor.png')
    assert resp.status == 503


async def test_card_setup_once(hass, loaded) -> None:
    from custom_components.s8_local.card import async_setup_card
    await async_setup_card(hass)  # second call is a no-op
