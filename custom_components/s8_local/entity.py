"""Base entity for the 360 S8 Local integration."""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .const import DEFAULT_DEVICE_NAME, DEVICE_IDENTIFIER, DOMAIN


def device_info() -> DeviceInfo:
    """Shared device for every entity. Rename it in HA (Settings → Devices → ✏️); HA keeps
    that as name_by_user, which overrides this default and survives restarts."""
    return DeviceInfo(identifiers={(DOMAIN, DEVICE_IDENTIFIER)}, name=DEFAULT_DEVICE_NAME,
                      manufacturer='360', model='S8')


_CoordinatorT = TypeVar('_CoordinatorT', bound=DataUpdateCoordinator[dict[str, Any]])


class S8Entity(CoordinatorEntity[_CoordinatorT], Generic[_CoordinatorT]):
    """Entity on the robot's device, named relative to it (has_entity_name)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: _CoordinatorT) -> None:
        super().__init__(coordinator)
        self._attr_device_info = device_info()

    @property
    def data(self) -> dict[str, Any]:
        return self.coordinator.data or {}

    @property
    def bridge_status(self) -> dict[str, Any]:
        """The bridge's /api/status (S8Coordinator only)."""
        return self.data.get('status') or {}
