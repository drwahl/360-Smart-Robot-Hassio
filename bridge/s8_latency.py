"""Start/dock latency: time from the bridge sending a command to the robot's ack
(cmd_response for that infoType) and to the first status (mode/subMode) change.

Each milestone is written to the event log as kind 'latency' with detail
{name, infoType, stage: 'ack'|'status', latency_ms, ...}. Stages not seen within
TIMEOUT_S are logged once as stage 'timeout' (on the next ingest).
"""
import threading
import time

TRACKED = {'21005', '21012'}   # start-like (21005) and dock (21012)
TIMEOUT_S = 180

_lock = threading.Lock()
_pending = {}   # infoType -> {'name', 'infoType', 'sent', 'mode', 'ack', 'status'}


def sent(log_event, name, info_type, mode=None, now=None):
    """Record a command send. mode: (mode, subMode) at send time."""
    info_type = str(info_type)
    if info_type not in TRACKED:
        return
    now = time.time() if now is None else now
    with _lock:
        _pending[info_type] = {'name': name, 'infoType': info_type, 'sent': now,
                               'mode': tuple(mode) if mode else None, 'ack': None, 'status': None}
    log_event('latency', f'{name} sent ({info_type})', source='ha',
              detail={'name': name, 'infoType': info_type, 'stage': 'sent', 'sent_at': round(now, 3)})


def _emit(log_event, p, stage, now, extra=None):
    ms = int(round((now - p['sent']) * 1000))
    detail = {'name': p['name'], 'infoType': p['infoType'], 'stage': stage, 'latency_ms': ms}
    detail.update(extra or {})
    log_event('latency', f"{p['name']} {stage} after {ms} ms", source='robot', detail=detail)
    return ms


def ack(log_event, info_type, result=None, now=None):
    now = time.time() if now is None else now
    with _lock:
        p = _pending.get(str(info_type))
        if not p or p['ack'] is not None:
            return None
        p['ack'] = now
        _done(info_type)
    return _emit(log_event, p, 'ack', now, {'result': result} if result is not None else None)


def status(log_event, mode, sub_mode=None, now=None):
    """Call on every status; logs the first mode/subMode change after each pending send."""
    now = time.time() if now is None else now
    out, expired = [], []
    with _lock:
        for it, p in list(_pending.items()):
            if now - p['sent'] > TIMEOUT_S:
                expired.append(p)
                del _pending[it]
                continue
            cur = (mode, sub_mode)
            if p['status'] is None:
                if p['mode'] is None:
                    p['mode'] = cur   # no baseline at send time: first status is the baseline
                elif cur != p['mode']:
                    p['status'] = now
                    out.append((p, {'from': list(p['mode']), 'to': list(cur)}))
                    _done(it)
    for p in expired:
        missing = [s for s in ('ack', 'status') if p[s] is None]
        _emit(log_event, p, 'timeout', now, {'missing': missing})
    return [_emit(log_event, p, 'status', now, extra) for p, extra in out]


def _done(info_type):
    p = _pending.get(str(info_type))
    if p and p['ack'] is not None and p['status'] is not None:
        del _pending[str(info_type)]


def reset():
    with _lock:
        _pending.clear()
