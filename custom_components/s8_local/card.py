"""Backend for the interactive map card.

Card (browser) -> HA websocket (authenticated as the HA user) -> this integration -> bridge.
The bridge token never reaches the browser. The floor image is served through an
authenticated HA view; the card fetches it with the user's access token.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import aiohttp
import probatio as vol  # HA 2026.12 websocket schemas are probatio
from aiohttp import web
from homeassistant.components import websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView

from .const import DOMAIN
from .coordinator import S8Coordinator, async_get_data

_LOGGER = logging.getLogger(__name__)
CARD_URL = '/s8_local_static/s8-map-card.js'
STRATEGY_URL = '/s8_local_static/s8-dashboard-strategy.js'  # dashboard strategy (custom:s8-local)
CARD_VERSION = '7'  # cache-bust for both scripts


def _bridge(hass: HomeAssistant) -> S8Coordinator:
    """Coordinator of the loaded entry (HomeAssistantError if none is loaded)."""
    return async_get_data(hass).coordinator


class FloorView(HomeAssistantView):
    """Bare floor plan PNG for the card (requires an HA login)."""
    url = '/api/s8_local/floor.png'
    name = 'api:s8_local:floor'
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass = request.app[KEY_HASS]
        try:
            png = await _bridge(hass).get_bytes('/api/card/floor.png')
        except (aiohttp.ClientError, HomeAssistantError) as exc:
            return web.Response(status=503, text=str(exc))
        return web.Response(body=png, content_type='image/png', headers={'Cache-Control': 'no-store'})


@websocket_api.websocket_command({vol.Required('type'): 's8_local/card'})
@websocket_api.async_response
async def ws_card(hass: HomeAssistant, connection: websocket_api.ActiveConnection,
                  msg: dict[str, Any]) -> None:
    try:
        data: dict[str, Any] = await _bridge(hass).get('/api/card')
    except (aiohttp.ClientError, HomeAssistantError) as exc:
        connection.send_error(msg['id'], 'unavailable', str(exc)); return
    bridge = _bridge(hass)
    status = (bridge.data or {}).get('status') or {}
    data['asleep'] = status.get('asleep', False)
    data['auto_wake'] = bridge.auto_wake
    connection.send_result(msg['id'], data)


_ZONE_ACTIONS = vol.In(['add', 'delete', 'label', 'restore'])


@websocket_api.websocket_command({
    vol.Required('type'): 's8_local/zone',
    vol.Required('action'): _ZONE_ACTIONS,
    vol.Optional('zone_id'): vol.All(vol.Coerce(int), vol.Range(min=0)),
    vol.Optional('snapshot'): vol.All(vol.Coerce(int), vol.Range(min=1)),
    vol.Optional('zone_type'): vol.In(['no_go', 'no_mop', 'wall']),
    vol.Optional('points'): [[vol.Coerce(int)]],
    vol.Optional('label'): vol.All(str, vol.Length(max=48)),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_zone(hass: HomeAssistant, connection: websocket_api.ActiveConnection,
                  msg: dict[str, Any]) -> None:
    """Zone edits from the card (admin only: they change the robot's map)."""
    b = _bridge(hass)
    a = msg['action']
    r: Any
    try:
        if a == 'add':
            body: dict[str, Any] = {'type': msg['zone_type'], 'points': msg['points']}
            if msg.get('label'): body['label'] = msg['label']
            r = await b.post('/api/zones/add', body, timeout=150)
        elif a == 'delete':
            r = await b.post(f"/api/zones/{msg['zone_id']}/delete", {}, timeout=150)
        elif a == 'label':
            r = await b.post(f"/api/zones/{msg['zone_id']}/label", {'label': msg.get('label', '')})
        else:
            r = await b.post(f"/api/zones/restore/{msg['snapshot']}", {}, timeout=150)
    except aiohttp.ClientResponseError as exc:
        connection.send_error(msg['id'], 'robot_error', exc.message or str(exc.status)); return
    except (aiohttp.ClientError, HomeAssistantError, KeyError) as exc:
        connection.send_error(msg['id'], 'failed', str(exc)); return
    await b.async_request_refresh()
    connection.send_result(msg['id'], r)


@websocket_api.websocket_command({
    vol.Required('type'): 's8_local/clean_rooms',
    vol.Required('rooms'): vol.All([vol.Coerce(int)], vol.Length(min=1)),
})
@websocket_api.async_response
async def ws_clean_rooms(hass: HomeAssistant, connection: websocket_api.ActiveConnection,
                         msg: dict[str, Any]) -> None:
    try:
        from .vacuum import room_clean_path
        b = _bridge(hass)
        status = (b.data or {}).get('status') or {}
        r = await b.post(room_clean_path(status), {'rooms': msg['rooms']}, timeout=90)
    except aiohttp.ClientResponseError as exc:
        connection.send_error(msg['id'], 'robot_error', exc.message or str(exc.status)); return
    except (aiohttp.ClientError, HomeAssistantError) as exc:
        connection.send_error(msg['id'], 'failed', str(exc)); return
    connection.send_result(msg['id'], r)


@websocket_api.websocket_command({
    vol.Required('type'): 's8_local/clean_areas',
    vol.Required('rects'): vol.All([[vol.Coerce(int)]], vol.Length(min=1, max=5)),
})
@websocket_api.async_response
async def ws_clean_areas(hass: HomeAssistant, connection: websocket_api.ActiveConnection,
                         msg: dict[str, Any]) -> None:
    """Zone clean from the card: rects = [[x1, y1, x2, y2], ...] in robot mm."""
    try:
        r = await _bridge(hass).post('/api/clean_areas', {'rects': msg['rects']}, timeout=90)
    except aiohttp.ClientResponseError as exc:
        connection.send_error(msg['id'], 'robot_error', exc.message or str(exc.status)); return
    except (aiohttp.ClientError, HomeAssistantError) as exc:
        connection.send_error(msg['id'], 'failed', str(exc)); return
    await _bridge(hass).async_request_refresh()
    connection.send_result(msg['id'], r)


async def async_setup_card(hass: HomeAssistant) -> None:
    """Register views, websocket commands and the card's JS (once per HA run)."""
    if hass.data.get(f'{DOMAIN}_card_ready'): return
    hass.data[f'{DOMAIN}_card_ready'] = True
    hass.http.register_view(FloorView)
    await hass.http.async_register_static_paths([
        StaticPathConfig('/s8_local_static', str(Path(__file__).parent / 'www'), cache_headers=False)])
    for cmd in (ws_card, ws_zone, ws_clean_rooms, ws_clean_areas):
        websocket_api.async_register_command(hass, cmd)
    from homeassistant.components.frontend import add_extra_js_url
    for url in (CARD_URL, STRATEGY_URL):
        add_extra_js_url(hass, f'{url}?v={CARD_VERSION}')
