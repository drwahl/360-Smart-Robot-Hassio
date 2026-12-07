"""Vacuum entity: start / pause / resume / return to dock, plus room cleaning (segments)."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import aiohttp
from homeassistant.components.vacuum import (Segment, StateVacuumEntity, VacuumActivity,
                                             VacuumEntityFeature)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.exceptions import ServiceValidationError
from .const import DOMAIN
from .coordinator import S8ConfigEntry, S8Coordinator, bridge_error
from .entity import S8Entity

_LOGGER = logging.getLogger(__name__)
PARALLEL_UPDATES = 1  # one robot command at a time

# S8 status "mode" -> HA activity. Seen on the S8: idle, sweep, pause, backcharge,
# charge, fullcharge, dormant. Others come from the app's status handling.
ACTIVITY: dict[Any, VacuumActivity] = {
    'sweep': VacuumActivity.CLEANING, 'clean': VacuumActivity.CLEANING, 'mop': VacuumActivity.CLEANING,
    'edgeClean': VacuumActivity.CLEANING, 'pointClean': VacuumActivity.CLEANING,
    'areaClean': VacuumActivity.CLEANING, 'totalClean': VacuumActivity.CLEANING,
    'pause': VacuumActivity.PAUSED,
    'backcharge': VacuumActivity.RETURNING,
    'charge': VacuumActivity.DOCKED, 'fullcharge': VacuumActivity.DOCKED,
    'idle': VacuumActivity.IDLE, 'dormant': VacuumActivity.IDLE, 'standby': VacuumActivity.IDLE,
}
FAN_SPEEDS = ['quiet', 'standard', 'strong', 'max']
WIND_POWER: dict[Any, str] = {0: 'quiet', 1: 'standard', 2: 'strong', 3: 'max'}  # status windPower (unverified mapping)


def room_clean_path(status: Mapping[str, Any]) -> str:
    """Room clean the app's way (bridge sets activeIds, sends 26100 start) when the bridge has
    local room settings on (S8_ROOMS_LOCAL); otherwise the older 21005 areaClean command."""
    return '/api/rooms/clean' if status.get('rooms_local_enabled') else '/api/command/rooms'


class S8Vacuum(S8Entity[S8Coordinator], StateVacuumEntity):
    _attr_name = None  # use the device name
    _attr_unique_id = '360_s8_vacuum'
    _attr_fan_speed_list = FAN_SPEEDS

    def _status(self) -> dict[str, Any]:
        return self.bridge_status

    @property
    def supported_features(self) -> VacuumEntityFeature:
        f = (VacuumEntityFeature.STATE | VacuumEntityFeature.START | VacuumEntityFeature.PAUSE
             | VacuumEntityFeature.RETURN_HOME | VacuumEntityFeature.STOP | VacuumEntityFeature.MAP
             | VacuumEntityFeature.SEND_COMMAND)
        if self._status().get('unverified_enabled'):
            f |= VacuumEntityFeature.FAN_SPEED | VacuumEntityFeature.CLEAN_SPOT | VacuumEntityFeature.CLEAN_AREA
        return f

    @property
    def available(self) -> bool:
        s = self._status()
        return bool(super().available and s.get('commands_enabled', False)
                    and (s.get('link') or {}).get('robot_connected', False))

    @property
    def activity(self) -> VacuumActivity | None:
        st = self._status()
        if (self.data.get('alerts') or {}).get('active'):
            return VacuumActivity.ERROR
        return ACTIVITY.get((st.get('status') or {}).get('mode'))

    @property
    def fan_speed(self) -> str | None:
        return WIND_POWER.get((self._status().get('status') or {}).get('windPower'))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        st = self._status(); s = st.get('status') or {}
        return {'mode': s.get('mode'), 'sub_mode': s.get('subMode'), 'battery': s.get('elec'),
                'asleep': st.get('asleep', False), 'last_command': st.get('last_command')}

    async def _send(self, path: str, body: dict[str, Any] | list[Any] | None = None) -> None:
        # start/dock wake the robot themselves; the bridge rejects anything that can't run
        # while asleep (unless auto-wake is on) with a clear message.
        await self.coordinator.command(path, body or {})

    async def async_start(self) -> None:
        # Resume a paused run rather than starting a new full clean.
        mode = (self._status().get('status') or {}).get('mode')
        await self._send('/api/command/resume' if mode == 'pause' else '/api/command/start')

    async def async_pause(self) -> None:
        await self._send('/api/command/pause')

    async def async_stop(self, **kwargs: Any) -> None:
        # The S8 has no separate "stop"; pausing is the app's stop.
        await self._send('/api/command/pause')

    async def async_return_to_base(self, **kwargs: Any) -> None:
        await self._send('/api/command/dock')

    async def async_clean_spot(self, **kwargs: Any) -> None:
        await self._send('/api/command/spot')

    async def async_set_fan_speed(self, fan_speed: str, **kwargs: Any) -> None:
        if fan_speed not in FAN_SPEEDS:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key='unknown_fan_speed',
                                         translation_placeholders={'fan_speed': str(fan_speed)})
        await self._send('/api/setting/suction', {'value': fan_speed})

    async def async_get_segments(self) -> list[Segment]:
        try:
            rooms: list[dict[str, Any]] = await self.coordinator.get('/api/rooms')
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise bridge_error(exc) from exc
        return [Segment(id=str(r['id']), name=r['name']) for r in rooms]

    async def async_clean_segments(self, segment_ids: list[str], **kwargs: Any) -> None:
        try: ids = [int(i) for i in segment_ids]
        except ValueError as exc:
            raise ServiceValidationError(translation_domain=DOMAIN,
                                         translation_key='room_ids_integers') from exc
        await self._send(room_clean_path(self._status()), {'rooms': ids})

    async def async_send_command(self, command: str, params: dict[str, Any] | list[Any] | None = None,
                                 **kwargs: Any) -> None:
        """Escape hatch: command 'edge'/'spot'/'rooms'/..., or 'setting:<name>' with params {'value': ...}."""
        if command.startswith('setting:'):
            await self._send(f"/api/setting/{command.split(':',1)[1]}", params or {})
        else:
            await self._send(f'/api/command/{command}', params or {})


async def async_setup_entry(hass: HomeAssistant, entry: S8ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([S8Vacuum(entry.runtime_data.coordinator)])
