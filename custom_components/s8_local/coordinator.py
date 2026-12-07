"""Data update coordinators for the 360 S8 Local integration.

`S8Coordinator` polls the bridge's status/maps/history (15 s) and owns the HTTP helpers every
entity, service and websocket command uses; `ScheduleCoordinator` polls the robot's schedules
(5 min, each read is a robot round-trip). The bridge is the only thing this integration talks to.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import aiohttp
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (ConfigEntryAuthFailed, HomeAssistantError,
                                      ServiceValidationError)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, EVENT_ALERT, LOGGER, PROBLEM_CATEGORIES
from .rules import wants_auto_wake
from .setup_helpers import base_url

AUTH_FAILED = (401, 403)


@dataclass
class S8Data:
    """Runtime data of a loaded config entry (entry.runtime_data)."""
    coordinator: S8Coordinator
    schedule: ScheduleCoordinator


S8ConfigEntry = ConfigEntry[S8Data]


def async_get_data(hass: HomeAssistant, config_entry_id: str | None = None) -> S8Data:
    """Runtime data of the targeted (or the only) loaded entry; ServiceValidationError otherwise."""
    if config_entry_id:
        entry = hass.config_entries.async_get_entry(config_entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key='entry_not_found',
                                         translation_placeholders={'entry_id': config_entry_id})
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key='entry_not_loaded',
                                         translation_placeholders={'title': entry.title})
        data: S8Data = entry.runtime_data
        return data
    entries: list[S8ConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key='not_loaded')
    if len(entries) > 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key='multiple_entries')
    return entries[0].runtime_data


def bridge_error(exc: Exception, what: str = '360 S8') -> HomeAssistantError:
    """HomeAssistantError for a failed bridge request (refusal message or connection problem)."""
    if isinstance(exc, aiohttp.ClientResponseError):
        return HomeAssistantError(translation_domain=DOMAIN, translation_key='bridge_refused',
                                  translation_placeholders={'what': what,
                                                            'message': str(exc.message or exc.status)})
    return HomeAssistantError(translation_domain=DOMAIN, translation_key='bridge_unreachable',
                              translation_placeholders={'what': what,
                                                        'error': str(exc or type(exc).__name__)})


class S8Coordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Bridge status, maps, history, zones and rooms (polled every 15 s)."""

    config_entry: S8ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: S8ConfigEntry, host: str, token: str,
                 auto_wake: bool = False, port: int | None = None) -> None:
        super().__init__(hass, LOGGER, config_entry=entry, name='360 S8 local',
                         update_interval=timedelta(seconds=15))
        self.base = base_url(host, port)
        self.headers = {'Authorization': 'Bearer ' + token}
        self.auto_wake = auto_wake
        self._robot_connected: bool | None = None

    async def get(self, path: str, timeout: float = 10) -> Any:
        """GET JSON from the bridge (the decoded body: dict or list, shape per endpoint)."""
        session = async_get_clientsession(self.hass)
        async with session.get(self.base + path, headers=self.headers,
                               timeout=aiohttp.ClientTimeout(total=timeout)) as response:
            response.raise_for_status()
            return await response.json()

    async def get_bytes(self, path: str, timeout: float = 10) -> bytes:
        """GET a binary body (map images) from the bridge."""
        session = async_get_clientsession(self.hass)
        async with session.get(self.base + path, headers=self.headers,
                               timeout=aiohttp.ClientTimeout(total=timeout)) as response:
            response.raise_for_status()
            return await response.read()

    async def post(self, path: str, body: Any = None, timeout: float = 15) -> Any:
        """POST to the bridge; raises aiohttp errors (ClientResponseError carries the bridge's
        `error` text as message)."""
        # Commands/schedule/zone writes may wake a dormant robot first (~20-75 s).
        if self.auto_wake and isinstance(body, dict) and wants_auto_wake(path):
            body = {**body, 'auto_wake': True}
            timeout = max(timeout, 150)
        session = async_get_clientsession(self.hass)
        async with session.post(self.base + path, headers=self.headers, json=body,
                                timeout=aiohttp.ClientTimeout(total=timeout)) as response:
            if response.status >= 400:
                try:
                    msg = str((await response.json()).get('error') or response.reason or '')
                except (aiohttp.ContentTypeError, ValueError, AttributeError):
                    msg = response.reason or ''
                raise aiohttp.ClientResponseError(response.request_info, response.history,
                                                  status=response.status, message=msg)
            return await response.json()

    async def command(self, path: str, body: Any = None, timeout: float = 15,
                      what: str = '360 S8', refresh: bool = True) -> Any:
        """POST for an action: every failure becomes a HomeAssistantError shown to the user."""
        try:
            result = await self.post(path, body if body is not None else {}, timeout=timeout)
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise bridge_error(exc, what) from exc
        if refresh:
            await self.async_request_refresh()
        return result

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            status = await self.get('/api/status')
            materials = await self.get('/api/materials')
            maps = await self.get('/api/maps')
            # One call for both views: `stories` = what HA offers by default (bridge-classified
            # visible maps), `all_stories` = everything incl. hidden (services match against it).
            all_stories = await self.get('/api/stories?all=1')
            stories = [s for s in all_stories if s.get('visible', True)]
            alerts = await self.get('/api/alerts?limit=10')
            history = await self.get('/api/history?limit=10')
            events = await self._optional('/api/events?limit=25', [])
            zones = await self._optional('/api/zones', None)  # no map yet
            rooms = await self._optional('/api/rooms/settings', None)  # no map yet / older bridge
        except aiohttp.ClientResponseError as exc:
            if exc.status in AUTH_FAILED:
                raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key='auth_failed',
                                            translation_placeholders={'status': str(exc.status)}) from exc
            raise UpdateFailed(translation_domain=DOMAIN, translation_key='update_failed',
                               translation_placeholders={'error': str(exc)}) from exc
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            raise UpdateFailed(translation_domain=DOMAIN, translation_key='update_failed',
                               translation_placeholders={'error': str(exc)}) from exc
        self._log_robot_link(status)
        return {'status': status, 'materials': materials, 'maps': maps, 'stories': stories,
                'alerts': alerts, 'all_stories': all_stories, 'history': history, 'zones': zones,
                'events': events, 'rooms': rooms}

    async def _optional(self, path: str, default: Any) -> Any:
        try:
            return await self.get(path)
        except aiohttp.ClientResponseError as exc:
            if exc.status in AUTH_FAILED:
                raise
            return default

    def _log_robot_link(self, status: dict[str, Any]) -> None:
        """The bridge can be up while the robot is offline (vacuum entity unavailable): log the
        change once each way, at info level."""
        connected = bool((status.get('link') or {}).get('robot_connected', False))
        if self._robot_connected is not None and connected != self._robot_connected:
            if connected:
                LOGGER.info('360 S8 robot is connected to the bridge again')
            else:
                LOGGER.info('360 S8 robot is not connected to the bridge; vacuum unavailable')
        elif self._robot_connected is None and not connected:
            LOGGER.info('360 S8 robot is not connected to the bridge; vacuum unavailable')
        self._robot_connected = connected

    async def async_alert_listener(self) -> None:
        """Long-poll the bridge and turn robot problems into HA events + notifications.

        Fires `s8_local_alert` with {code, source, category, message} for automations
        (e.g. notify phones when category == 'stuck').
        """
        seq: int | None = None
        session = async_get_clientsession(self.hass)
        while True:
            try:
                if seq is None:  # start from "now"; don't replay old alerts on HA restart
                    seq = int((await self.get('/api/alerts?limit=1'))['seq'])
                async with session.get(f'{self.base}/api/alerts/wait?after={seq}&timeout=50',
                                       headers=self.headers,
                                       timeout=aiohttp.ClientTimeout(total=60)) as r:
                    r.raise_for_status()
                    body: dict[str, Any] = await r.json()
                if body['seq'] < seq:  # bridge restarted; resync without replay
                    seq = body['seq']
                    continue
                seq = body['seq']
                self._fire_alerts(body['alerts'])
                if body['alerts']:
                    await self.async_request_refresh()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001  bridge down/restarting: back off, keep listening
                LOGGER.debug('alert listener: %s', exc)
                seq = None
                await asyncio.sleep(10)

    def _fire_alerts(self, alerts: list[dict[str, Any]]) -> None:
        for a in alerts:
            self.hass.bus.async_fire(EVENT_ALERT, {k: a.get(k) for k in (
                'source', 'code', 'category', 'message', 'raised_at', 'restore_target')})
            # Every alert is an event (for automations); only real problems become notifications.
            # Informational notices ("cleaning completed", "dormant") are 'other'/'battery' notices.
            if a.get('source') != 'notice' or a.get('category') in PROBLEM_CATEGORIES:
                persistent_notification.async_create(
                    self.hass, a['message'], title='360 S8 robot vacuum',
                    notification_id=f"{DOMAIN}_{a['source']}_{a['code']}")


class ScheduleCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Schedules change rarely and each read is a robot round-trip: poll every 5 min."""

    config_entry: S8ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: S8ConfigEntry, bridge: S8Coordinator) -> None:
        super().__init__(hass, LOGGER, config_entry=entry, name='360 S8 schedule',
                         update_interval=timedelta(minutes=5))
        self.bridge = bridge

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            view: dict[str, Any] = await self.bridge.get('/api/schedule', timeout=60)  # robot round-trip
            return view
        except aiohttp.ClientResponseError as exc:
            # 503 right after a bridge restart: no cache yet and the robot round-trip timed
            # out or the robot is asleep. Keep the last known schedule instead of going unavailable.
            if self.data and exc.status == 503:
                return self.data
            raise UpdateFailed(translation_domain=DOMAIN, translation_key='schedule_unavailable',
                               translation_placeholders={'error': str(exc.message or exc.status)}) from exc
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            if self.data:
                return self.data
            raise UpdateFailed(translation_domain=DOMAIN, translation_key='schedule_unavailable',
                               translation_placeholders={'error': str(exc)}) from exc

    async def change(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        view: dict[str, Any] = await self.bridge.command(path, body or {}, timeout=150,
                                                         what='360 S8 schedule', refresh=False)
        self.async_set_updated_data(view)
        return view
