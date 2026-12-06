"""Fixtures for the s8_local integration tests: a fake bridge behind aioclient_mock.

Placeholder data only (documentation IPs, synthetic map ids); nothing contacts a real bridge,
robot or 360's cloud.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from unittest.mock import Mock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.s8_local.const import DOMAIN

HOST = '192.0.2.10'
PORT = 8787
TOKEN = 'test-token'
BASE = f'http://{HOST}:{PORT}'
ENTRY_DATA = {'host': HOST, 'port': PORT, 'token': TOKEN}


class Response(AiohttpClientMockResponse):
    """aioclient_mock response with the attributes the integration reads on errors."""

    request_info = Mock(real_url=BASE)
    reason = 'Error'


def status_payload(**over: Any) -> dict[str, Any]:
    s = {'commands_enabled': True, 'unverified_enabled': False, 'map_restore_enabled': True,
         'rooms_local_enabled': False, 'asleep': False,
         'link': {'robot_connected': True},
         'status': {'mode': 'charge', 'elec': 87, 'windPower': 1, 'water': 1, 'cleanTime': 0,
                    'cleanArea': 0, 'errorState': 0, 'autoBoost': 1, 'vol': 5},
         'active_story': '1600000100'}
    s.update(over)
    return s


class FakeBridge:
    """Routes every request to canned JSON; tests tweak `routes`, `fail`, `status_code`."""

    def __init__(self) -> None:
        self.routes: dict[str, Any] = {
            '/api/status': status_payload(),
            '/api/materials': {'filter': {'remaining_percent': 80, 'total': 150},
                               'mainBrush': {'remaining_percent': 70},
                               'sideBrush': {'remaining_percent': 60},
                               'sensor': {'remaining_percent': 50}},
            '/api/maps': [],
            '/api/stories': [
                {'story_id': '1600000100', 'name': 'Downstairs', 'active': True,
                 'restorable': True, 'visible': True, 'pinned': True, 'created_at': 1},
                {'story_id': '1600000200', 'name': 'Upstairs', 'active': False,
                 'restorable': True, 'visible': True, 'created_at': 2},
                {'story_id': '1600000300', 'name': 'Old', 'active': False,
                 'restorable': True, 'visible': False, 'created_at': 3}],
            '/api/alerts': {'seq': 1, 'active': [], 'recent': []},
            '/api/history': [{'started_at': 1700000000, 'ended_at': 1700001800, 'mode': 'sweep',
                              'end_mode': 'charge', 'area': 30, 'duration': 1800}],
            '/api/events': [{'time': 1700000000, 'kind': 'mode', 'source': 'robot',
                             'summary': 'mode charge'}],
            '/api/zones': {'zones': [{'id': 0, 'type': 'no_go'}], 'snapshots': [{'id': 7}]},
            '/api/rooms/settings': {'rooms': [{'id': 3, 'name': 'Office'}]},
            '/api/rooms': [{'id': 3, 'name': 'Office'}],
            '/api/schedule': {'entries': [
                {'id': 'a1', 'index': 0, 'type': 'repeat', 'time': '03:00',
                 'days': ['mon', 'tue', 'wed', 'thu', 'fri'], 'enabled': True},
                {'type': 'do_not_disturb', 'index': 9, 'start': '22:00', 'end': '07:00',
                 'enabled': True}]},
            '/api/maps/current.png': b'\x89PNG fake',
        }
        self.fail = False            # connection error for every request
        self.status_code: int | None = None  # HTTP error for every request
        self.post_errors: dict[str, tuple[int, str]] = {}
        self.posts: list[tuple[str, Any]] = []
        self.alerts_wait: asyncio.Queue = asyncio.Queue()

    async def handle(self, method: str, url: Any, data: Any) -> Response:
        path = url.path
        if self.fail:
            from aiohttp import ClientConnectionError
            raise ClientConnectionError('bridge down')
        if self.status_code:
            return Response(method, url, status=self.status_code, json={'error': 'unauthorized'})
        if method.upper() == 'POST':
            body = json.loads(data) if isinstance(data, (str, bytes)) else data
            self.posts.append((path, body))
            if path in self.post_errors:
                code, msg = self.post_errors[path]
                if msg is None:  # proxy/HTML error page instead of the bridge's JSON
                    return Response(method, url, status=code, text='<html>')
                return Response(method, url, status=code, json={'error': msg})
            if path.startswith('/api/schedule/'):
                return Response(method, url, json=self.routes['/api/schedule'])
            return Response(method, url, json={'ok': True})
        if path == '/api/alerts/wait':
            body = await self.alerts_wait.get()  # long-poll: blocks until a test pushes
            return Response(method, url, json=body)
        if path not in self.routes:
            return Response(method, url, status=404, json={'error': 'not found'})
        value = self.routes[path]
        if isinstance(value, Exception):
            raise value
        if isinstance(value, bytes):
            return Response(method, url, response=value)
        if isinstance(value, int) and not isinstance(value, bool):
            return Response(method, url, status=value, json={'error': 'x'})
        return Response(method, url, json=value)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ from the repo."""
    return


@pytest.fixture(autouse=True)
def no_card():
    """The map card registers frontend resources; not needed for these tests."""
    with patch('custom_components.s8_local.card.async_setup_card', return_value=None):
        yield


@pytest.fixture
def bridge(aioclient_mock) -> FakeBridge:
    fake = FakeBridge()
    aioclient_mock.get(re.compile(re.escape(BASE) + '/.*'), side_effect=fake.handle)
    aioclient_mock.post(re.compile(re.escape(BASE) + '/.*'), side_effect=fake.handle)
    return fake


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA), unique_id=HOST,
                           title=f'360 S8 ({HOST})')


@pytest.fixture
async def loaded(hass, bridge, entry) -> MockConfigEntry:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
