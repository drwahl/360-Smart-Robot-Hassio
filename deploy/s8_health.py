#!/usr/bin/env python3
"""Health check for the S8 proxy (cn360-proxy) and, optionally, the S8 bridge.

Stdlib only, so it runs on the host and inside the proxy container (Docker HEALTHCHECK).

Proxy check: the configured TCP ports must be in LISTEN state. This reads
/proc/net/tcp{,6} instead of connecting, on purpose: a connection to the robot port (80)
is taken by the proxy as "robot connected" (it dials the cloud, and the disconnect tears
the cloud link down again), and a connection to 4468 counts as a local-control client.
A health probe must never do either.

Bridge check (skipped when S8_BRIDGE_URL is empty or --proxy-only is given):
GET <S8_BRIDGE_URL>/api/health must answer 200 {"ok": true}. Pass --require-stream to also
require the bridge's connection to the proxy's control stream (port 4468).

Environment:
  S8_HEALTH_PORTS   space-separated ports that must listen (default "8080 80 4468":
                    mitmproxy, ROBOT_PORT, LOCAL_CONTROL_PORT)
  S8_BRIDGE_URL     bridge base URL (default http://127.0.0.1:8787; empty = skip)
  S8_HEALTH_TIMEOUT HTTP timeout in seconds (default 3)

Exit status: 0 healthy, 1 proxy unhealthy, 2 proxy healthy but bridge unhealthy.
"""
import json
import os
import sys
import urllib.request

LISTEN = '0A'


def listening_ports(paths=('/proc/net/tcp', '/proc/net/tcp6')):
    ports = set()
    for path in paths:
        try:
            with open(path) as f:
                next(f, None)
                for line in f:
                    cols = line.split()
                    if len(cols) > 3 and cols[3] == LISTEN:
                        ports.add(int(cols[1].rsplit(':', 1)[1], 16))
        except OSError:
            continue
    return ports


def check_proxy(ports, listening=None):
    listening = listening_ports() if listening is None else listening
    missing = [p for p in ports if p not in listening]
    return (not missing), ('proxy ok' if not missing else f'proxy ports not listening: {missing}')


def check_bridge(url, timeout=3.0, require_stream=False):
    try:
        with urllib.request.urlopen(url.rstrip('/') + '/api/health', timeout=timeout) as r:
            body = json.loads(r.read() or b'{}')
    except (OSError, ValueError) as e:
        return False, f'bridge unreachable: {e}'
    if not body.get('ok'):
        return False, f'bridge not ok: {body}'
    if require_stream and not body.get('proxy_stream'):
        return False, 'bridge up but not connected to the proxy control stream'
    return True, 'bridge ok'


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    quiet = '-q' in argv
    ports = [int(p) for p in os.environ.get('S8_HEALTH_PORTS', '8080 80 4468').split()]
    ok, msg = check_proxy(ports)
    if not quiet: print(msg)
    if not ok: return 1
    url = os.environ.get('S8_BRIDGE_URL', 'http://127.0.0.1:8787')
    if '--proxy-only' in argv or not url:
        return 0
    ok, msg = check_bridge(url, float(os.environ.get('S8_HEALTH_TIMEOUT', '3')),
                           '--require-stream' in argv)
    if not quiet: print(msg)
    return 0 if ok else 2


if __name__ == '__main__':
    sys.exit(main())
