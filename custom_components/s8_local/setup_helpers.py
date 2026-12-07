"""Pure helpers for the config flow (no Home Assistant imports, unit-tested in
bridge/test_s8_integration.py)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

DEFAULT_PORT = 8787
ADDON_UNIQUE_ID = 's8_local_addon'   # one add-on per HA instance -> one stable id
LOOPBACK = ('127.0.0.1', 'localhost', '::1')


def base_url(host: str, port: int | None = None) -> str:
    """http://host:port for the bridge; IPv6 literals get brackets."""
    host = str(host).strip()
    if ':' in host and not host.startswith('['):
        host = f'[{host}]'
    return f'http://{host}:{int(port or DEFAULT_PORT)}'


def entry_port(data: Mapping[str, Any]) -> int:
    """Port from config-entry data; entries from before the port field use 8787."""
    return int(data.get('port') or DEFAULT_PORT)


def discovery_data(config: Mapping[str, Any] | None) -> dict[str, Any]:
    """Config-entry data (host, port, token) from the add-on's discovery message.
    Raises ValueError if the message is unusable."""
    config = config or {}
    host = str(config.get('host') or '').strip()
    token = str(config.get('token') or '').strip()
    if not host or not token:
        raise ValueError('discovery message needs host and token')
    raw_port = config.get('port')
    port = DEFAULT_PORT if raw_port in (None, '') else int(raw_port)
    if not 0 < port < 65536:
        raise ValueError(f'bad port {port}')
    return {'host': host, 'port': port, 'token': token}


def _same_host(host_a: Any, host_b: Any) -> bool:
    a, b = str(host_a).strip().lower(), str(host_b).strip().lower()
    return a == b or (a in LOOPBACK and b in LOOPBACK)


def matching_entry(entries: Sequence[tuple[str | None, Mapping[str, Any]]],
                   data: Mapping[str, Any]) -> int | None:
    """Index of an existing entry (list of (unique_id, data) pairs) that the discovered add-on
    should take over: the add-on's own entry, else a manually added entry for the same
    bridge (same host, loopback aliases equal, same port). None if there is none."""
    for i, (uid, _) in enumerate(entries):
        if uid == ADDON_UNIQUE_ID:
            return i
    for i, (_, d) in enumerate(entries):
        if _same_host(d.get('host', ''), data['host']) and entry_port(d) == data['port']:
            return i
    return None
