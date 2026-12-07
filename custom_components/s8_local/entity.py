"""Base entity for the 360 S8 Local integration."""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .const import DEFAULT_DEVICE_NAME, DEVICE_IDENTIFIER, DOMAIN


def robot_serial(data: dict[str, Any] | None) -> str | None:
    """The robot's serial number, from the cleanId ('<serial>-<unix time>') of the map in use.

    The robot reports no firmware version or serial field of its own to the bridge; None
    until the robot has reported a map."""
    status = ((data or {}).get('status') or {}).get('status') or {}
    serial, sep, stamp = str(status.get('cleanId') or '').rpartition('-')
    return serial if sep and serial.isalnum() and stamp.isdigit() else None


def device_info(data: dict[str, Any] | None = None) -> DeviceInfo:
    """Shared device for every entity. Rename it in HA (Settings → Devices → ✏️); HA keeps
    that as name_by_user, which overrides this default and survives restarts.

    `data` is the S8Coordinator's data (adds the serial number when known)."""
    info = DeviceInfo(identifiers={(DOMAIN, DEVICE_IDENTIFIER)}, name=DEFAULT_DEVICE_NAME,
                      manufacturer='360', model='S8')
    if serial := robot_serial(data):
        info['serial_number'] = serial
    return info


_CoordinatorT = TypeVar('_CoordinatorT', bound=DataUpdateCoordinator[dict[str, Any]])


class S8Entity(CoordinatorEntity[_CoordinatorT], Generic[_CoordinatorT]):
    """Entity on the robot's device, named relative to it (has_entity_name)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: _CoordinatorT) -> None:
        super().__init__(coordinator)
        bridge = getattr(coordinator, 'bridge', coordinator)  # ScheduleCoordinator -> S8Coordinator
        self._attr_device_info = device_info(bridge.data)

    @property
    def data(self) -> dict[str, Any]:
        return self.coordinator.data or {}

    @property
    def bridge_status(self) -> dict[str, Any]:
        """The bridge's /api/status (S8Coordinator only)."""
        return self.data.get('status') or {}
