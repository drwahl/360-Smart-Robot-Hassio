"""Pure helpers shared by the integration's entities and the coordinator. No Home Assistant
imports, so the bridge's unit tests can exercise them directly."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# Writes that may need a dormant robot woken first (the bridge decides per request whether a
# wake is really needed; the coordinator adds auto_wake when the HA auto-wake switch is on).
AUTO_WAKE_PREFIXES = ('/api/command/', '/api/setting/', '/api/schedule/', '/api/rooms/', '/api/zones/')
AUTO_WAKE_PATHS = ('/api/clean_areas',)


def wants_auto_wake(path: str) -> bool:
    return path.startswith(AUTO_WAKE_PREFIXES) or path in AUTO_WAKE_PATHS

def command_available(status: Mapping[str, Any] | None, needs_commands: bool = False,
                      unverified: bool = False) -> bool:
    """Whether a command entity should be available, given the bridge's /api/status."""
    s = status or {}
    if needs_commands and not s.get('commands_enabled'): return False
    if unverified and not s.get('unverified_enabled'): return False
    return True


# Quick-action buttons: key (unique_id suffix and translation_key; names in strings.json,
# icons in icons.json) -> (bridge path, unverified, config category?)
ACTION_BUTTONS: dict[str, tuple[str, bool, bool]] = {
    'edge_clean': ('/api/command/edge', True, False),
    'spot_clean': ('/api/command/spot', True, False),
    'find': ('/api/command/find', True, False),
    'reboot': ('/api/command/reboot', True, True),
}
