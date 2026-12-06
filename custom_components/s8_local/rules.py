"""Pure helpers shared by the integration's entities and the coordinator. No Home Assistant
imports, so the bridge's unit tests can exercise them directly."""

def command_available(status, needs_commands=False, unverified=False):
    """Whether a command entity should be available, given the bridge's /api/status."""
    s = status or {}
    if needs_commands and not s.get('commands_enabled'): return False
    if unverified and not s.get('unverified_enabled'): return False
    return True


# Quick-action buttons: key -> (name, bridge path, unverified, icon, config category?)
ACTION_BUTTONS = {
    'edge_clean': ('Edge clean', '/api/command/edge', True, 'mdi:border-outside', False),
    'spot_clean': ('Spot clean', '/api/command/spot', True, 'mdi:target', False),
    'find': ('Find robot', '/api/command/find', True, 'mdi:map-marker-question', False),
    'reboot': ('Restart robot', '/api/command/reboot', True, 'mdi:restart', True),
}
