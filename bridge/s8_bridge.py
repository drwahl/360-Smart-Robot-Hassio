"""S8 local bridge: status/map/history API, local consumable baselines and
multi-story map restore.

Run with S8_BIND=127.0.0.1 by default. For LAN access set S8_BIND to the
bridge host's LAN address and supply S8_TOKEN_FILE. Never
expose the endpoint directly to the Internet. The only robot command is the
opt-in map restore (S8_ENABLE_MAP_RESTORE=true); no movement commands exist.
"""
import json
import logging
import os
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,parse_qs

from s8_local import Store, map_metadata, map_frame, render_map, load_code_table
import s8_latency

STATE = Store(os.environ.get('S8_STATE', str(Path(__file__).with_name('state.sqlite3'))))
load_code_table(os.environ.get('S8_CODE_TABLE', str(Path(__file__).with_name('error_codes.json'))))
LOCK = threading.RLock()
TOKEN_PATH = os.environ.get('S8_TOKEN_FILE')
TOKEN = Path(TOKEN_PATH).read_text().strip() if TOKEN_PATH else None
# Directory where the proxy stores captured map files (<cleanId>.gz + <cleanId>.json).
STORY_DIR = Path(os.environ.get('S8_STORY_DIR', '/nonexistent'))
# Restoring a map changes what the robot will clean. Opt-in until tested in person.
ENABLE_RESTORE = os.environ.get('S8_ENABLE_MAP_RESTORE', '').lower() == 'true'
RESTORE_TIMEOUT = 150  # robot took ~100 s to push the restored map in the capture
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('s8')


def story_files():
    """Restorable map files captured by the proxy: {cleanId: {md5,size,host}}."""
    from s8_local import valid_clean_id
    out = {}
    if not STORY_DIR.is_dir(): return out
    for meta in STORY_DIR.glob('*.json'):
        try: info = json.loads(meta.read_text())
        except (OSError, ValueError): continue
        cid = info.get('clean_id')
        if valid_clean_id(cid) and meta.stem == cid and len(str(info.get('md5',''))) == 32:
            out[cid] = info
    return out


def list_stories(show_all=False):
    """Saved maps for the API/HA. Default: only maps worth offering (pinned, in use, restorable,
    named, or explicitly un-hidden), pinned first. show_all: everything, with hidden_reason."""
    files = story_files()
    stories = STATE.stories(extra_files={cid: info['md5'] for cid, info in files.items()})
    if not show_all: stories = [s for s in stories if s['visible']]
    return sorted(stories, key=lambda s: (not s['pinned'], s['created_at'] or 0))


def story_file_ids():
    return {cid: info['md5'] for cid, info in story_files().items()}


# Off by default: with S8_AUTO_RESTORE_PINNED=true (and S8_ENABLE_MAP_RESTORE=true) the bridge
# restores the pinned map by itself once the robot is back on the dock after it replaced or
# dropped its map. Otherwise it only alerts and the user restores with one call.
AUTO_RESTORE_PINNED = os.environ.get('S8_AUTO_RESTORE_PINNED', '').lower() == 'true'
AUTO_RESTORE_WINDOW = 24 * 3600  # give up on a pending auto-restore after this long
PENDING_RESTORE: dict = {}       # {'target', 'at', 'kind'} while an auto-restore is waiting


RESTORE: dict = {'state': 'idle'}  # idle | sent | done | failed


class RobotAsleep(Exception):
    """Robot is dormant and won't act on commands until woken physically."""


class UnsafeStart(Exception):
    """Starting here would likely make the robot replace its saved map."""

# Robot commands from HA. Opt-in via S8_ENABLE_COMMANDS; settings that were never
# exercised on the S8 additionally need S8_ENABLE_UNVERIFIED=true.
ENABLE_COMMANDS = os.environ.get('S8_ENABLE_COMMANDS', '').lower() == 'true'
ENABLE_UNVERIFIED = os.environ.get('S8_ENABLE_UNVERIFIED', '').lower() == 'true'
LAST_COMMAND: dict = {}


# The S8 goes "dormant" (notice 6203) when idle off the charger. Observed on the S8:
#  - it stays connected and still answers reads (21002 schedule, 21019 wifi) and pause
#  - start (21005) and dock (21012) wake it (~19 s), then it acts on them
#  - settings (21024) are ignored while dormant
# So: wake-capable commands pass through; reads pass through; everything else either
# fails fast, or (auto_wake) wakes the robot with start -> pause first.
ASLEEP_MODES = {'dormant', 'sleep'}
ASLEEP_MESSAGE = ('robot is asleep (it sleeps when idle off the charger); press any button on it, '
                  'put it on the dock, or enable auto-wake, then try again')
WAKES_ROBOT = {'21005', '21012'}           # start, dock: wake the robot themselves
WORKS_ASLEEP = {'21002', '21019', '21017'}  # schedule read, wifi info, pause
# '30000' composites are gated too (zone writes); untested while dormant.
WAKE_TIMEOUT = 60
WAKE_LOCK = threading.Lock()


def robot_asleep():
    return STATE.get_state('status').get('mode') in ASLEEP_MODES


def _raw_send(info_type, data):
    with socket.create_connection((os.environ.get('S8_PROXY','127.0.0.1'),4468),5) as sock:
        sock.sendall(json.dumps({'infoType': info_type, 'data': data}).encode())


def wake_safety_problem():
    """Why auto-wake (start, then pause) would be unsafe right now, or None.

    Starting the S8 where it can't localise makes it build a NEW map and discard the saved one
    (this happened on 2026-12-04 from the office). Only wake when the robot is on a saved map
    and its last known position is inside one of that map's rooms."""
    st = STATE.get_state('status')
    cid = st.get('cleanId')
    if not cid: return 'robot has no map loaded'
    m = STATE.get_story(cid)
    if not m: return 'robot is on a map the bridge has not seen yet'
    pos = st.get('pos')
    if not isinstance(pos, list) or len(pos) != 2 or pos == [0, 0]:
        return 'robot position is unknown'
    if not any(_inside(pos, r.get('vertexs') or []) for r in (m.get('smartArea') or {}).get('value', [])):
        return 'robot is outside the rooms of its saved map'
    return None


def _inside(p, poly):
    x, y = p; inside = False; j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]; xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-9) + xi:
            inside = not inside
        j = i
    return inside


def _wait_ack_or_awake(info_type, sent_at, deadline):
    """Block until the robot acks `info_type` (sent at `sent_at`) or reports it is awake.
    Returns True if it acked. Status pushes don't notify REPLY_COND, so poll in short steps."""
    acked = lambda: REPLIES.get(info_type, (0,))[0] >= sent_at
    with REPLY_COND:
        while not acked() and robot_asleep() and time.time() < deadline:
            REPLY_COND.wait(timeout=min(0.2, max(deadline - time.time(), 0)))
        return acked()


# How auto-wake wakes the robot. start_pause: 21005 start, pause on its ack (live-tested with a
# fixed wait: ~30 s, robot may move briefly). dock_stop: 21012 dock, stop on its ack (untested;
# should only turn towards the dock). Both refuse off the saved map.
WAKE_METHODS = {
    'start_pause': (('21005', {'mode': 'totalClean'}), ('21017', {'cmd': 'pause'})),
    'dock_stop': (('21012', {'cmd': 'start'}), ('21012', {'cmd': 'stop'})),
}
WAKE_METHOD = os.environ.get('S8_WAKE_METHOD', 'start_pause').strip().lower() or 'start_pause'
if WAKE_METHOD not in WAKE_METHODS:
    raise SystemExit(f'S8_WAKE_METHOD must be one of {sorted(WAKE_METHODS)}')
RESTING_MODES = ('pause', 'idle', 'charge', 'fullcharge')
WAKE_SETTLE = 15  # s to wait for a resting mode after waking


def wake_robot():
    """Wake a dormant robot with S8_WAKE_METHOD: send the waking command, and the moment the robot
    acks it (or reports itself awake, whichever comes first) send the stopping command, so it
    barely moves. Returns seconds taken; raises RobotAsleep if it does not wake in time."""
    if not robot_asleep(): return 0.0
    problem = wake_safety_problem()
    if problem:
        STATE.log_event('command', f'auto-wake refused: {problem}', source='ha')
        raise RobotAsleep(f'auto-wake refused: {problem}. Starting it here could make it replace its '
                          'saved map with a new one. Wake it with a button press instead.')
    (wake_info, wake_data), (stop_info, stop_data) = WAKE_METHODS[WAKE_METHOD]
    with WAKE_LOCK:
        if not robot_asleep(): return 0.0  # another request woke it while we waited
        t0 = time.time()
        log.warning('auto-wake (%s): robot dormant, sending %s', WAKE_METHOD, wake_info)
        STATE.log_event('command', f'auto-wake ({WAKE_METHOD})', source='ha')
        deadline = t0 + WAKE_TIMEOUT
        _raw_send(wake_info, wake_data)
        acked = _wait_ack_or_awake(wake_info, t0, deadline)
        if acked or not robot_asleep():
            _raw_send(stop_info, stop_data)  # stop right away; pause/stop are answered while dormant
        while time.time() < deadline and robot_asleep():
            time.sleep(0.5)
        if robot_asleep():
            _raw_send(stop_info, stop_data)  # in case it wakes later and acts on the queued command
            raise RobotAsleep('auto-wake failed: robot did not wake within '
                              f'{WAKE_TIMEOUT}s; press a button on it')
        # Let the status settle before the real command. If the stop landed before the robot
        # finished waking and the queued start/dock then ran anyway, send the stop once more.
        t1 = time.time(); retried = False
        while time.time() < t1 + WAKE_SETTLE and STATE.get_state('status').get('mode') not in RESTING_MODES:
            if not retried and time.time() > t1 + WAKE_SETTLE / 3:
                _raw_send(stop_info, stop_data); retried = True
            time.sleep(0.1)
        took = time.time() - t0
        log.warning('auto-wake: robot awake after %.1fs (ack %s, mode %s)', took, acked,
                    STATE.get_state('status').get('mode'))
        return took


def ensure_awake(info_type, auto_wake):
    """Gate one command on the robot's sleep state."""
    if not robot_asleep() or info_type in WAKES_ROBOT or info_type in WORKS_ASLEEP:
        return 0.0
    if not auto_wake: raise RobotAsleep(ASLEEP_MESSAGE)
    return wake_robot()


def send_command(kind, name, body):
    """kind: 'action' or 'setting'. Returns what was sent. Raises ValueError/PermissionError."""
    import s8_commands as sc
    if not ENABLE_COMMANDS: raise PermissionError('robot commands disabled (set S8_ENABLE_COMMANDS=true)')
    if kind == 'action':
        if name not in sc.ACTIONS: raise ValueError('unknown action')
        cmd = sc.movement(name, room_ids=body.get('rooms'), count=body.get('count'),
                          delay_ms=body.get('delay_ms'))
    elif kind == 'setting':
        if name not in sc.SETTINGS: raise ValueError('unknown setting')
        if 'value' not in body: raise ValueError('missing value')
        cmd = sc.settings(name, body['value'])
    else:
        raise ValueError('unknown command kind')
    if not cmd.verified_on_s8 and not ENABLE_UNVERIFIED:
        raise PermissionError(f'{name} has not been verified on the S8 (set S8_ENABLE_UNVERIFIED=true to try it)')
    if not STATE.current.get('link', {}).get('robot_connected'):
        raise ValueError('robot is not connected to the local proxy')
    if kind == 'action' and cmd.infoType == '21005' and not body.get('force'):
        st = STATE.get_state('status')
        docked = st.get('mode') in ('charge', 'fullcharge')
        problem = None if docked else wake_safety_problem()
        if problem:
            STATE.log_event('command', f'{name} refused: {problem}', source='ha')
            raise UnsafeStart(f'not starting: {problem}. Starting the robot where it cannot find its '
                              'position makes it build a NEW map and drop the saved one. Put it on the dock '
                              'or in a mapped room, or send again with force=true.')
    woke = ensure_awake(cmd.infoType, bool(body.get('auto_wake')))
    _raw_send(cmd.infoType, cmd.data)
    st = STATE.get_state('status')
    s8_latency.sent(STATE.log_event, name, cmd.infoType, (st.get('mode'), st.get('subMode')) if st else None)
    LAST_COMMAND.clear()
    LAST_COMMAND.update(kind=kind, name=name, infoType=cmd.infoType, data=cmd.data,
                        verified=cmd.verified_on_s8, at=time.time(), woke_robot_s=round(woke, 1) or None)
    log.warning('robot command sent: %s %s %s', kind, name, cmd.data)
    STATE.log_event('command', f'{kind} {name}' + (f' (woke robot in {woke:.0f}s)' if woke else ''),
                    source='ha', detail=cmd.data)
    return dict(LAST_COMMAND)


def restore_story(clean_id):
    """Send the same changeMap (21025) the app sends, pointing at the proxy-served copy.
    Requires the robot on the dock, where it never goes dormant, so auto-wake does not apply."""
    info = story_files().get(clean_id)
    if not info: raise ValueError('no captured map file for that story; switch to it once in the app first')
    status = STATE.get_state('status')
    if robot_asleep(): raise ValueError(ASLEEP_MESSAGE)
    if status.get('mode') not in ('charge', 'fullcharge'):
        raise ValueError('robot must be docked and charging to change maps')
    if status.get('cleanId') == clean_id: raise ValueError('that map is already in use')
    if RESTORE.get('state') == 'sent' and time.time() - RESTORE['at'] < RESTORE_TIMEOUT:
        raise ValueError('a map change is already in progress')
    url = f"https://{info['host']}/{clean_id}?s8local=1"
    cmd = {'infoType': '21025', 'data': {'cmd': 'changeMap', 'cleanId': clean_id,
                                          'downUrl': url, 'md5': info['md5']}}
    with socket.create_connection((os.environ.get('S8_PROXY','127.0.0.1'),4468),5) as sock:
        sock.sendall(json.dumps(cmd).encode())
    STATE.map_switch_expected(clean_id)
    STATE.log_event('command', f'map restore -> {clean_id}', source='ha')
    RESTORE.clear(); RESTORE.update(state='sent', target=clean_id, at=time.time(), previous=status.get('cleanId'))
    log.warning('map change sent: %s -> %s', status.get('cleanId'), clean_id)
    return dict(RESTORE)


def restore_progress():
    """Advance the restore state machine from observed robot state."""
    if RESTORE.get('state') != 'sent': return dict(RESTORE)
    if STATE.active_story() == RESTORE['target']:
        RESTORE['state'] = 'done'; RESTORE['finished'] = time.time()
        RESTORE['elapsed'] = round(RESTORE['finished'] - RESTORE['at'])
    elif time.time() - RESTORE['at'] > RESTORE_TIMEOUT:
        RESTORE['state'] = 'failed'; RESTORE['error'] = 'robot did not switch maps in time'
    return dict(RESTORE)


def pinned_target():
    """The pinned map to go back to (prefers the one the robot just lost), or None."""
    loss = STATE.get_state('last_map_loss')
    return STATE.pinned_restore_target(set(story_files()), from_id=loss.get('from'))


def restore_pinned(story_id=None):
    """One call 'put my home map back'. Same safety rules as restore_story (docked, opt-in).
    story_id: pick one of several pinned maps (floors); default: see pinned_target()."""
    if not ENABLE_RESTORE: raise PermissionError('map restore disabled (set S8_ENABLE_MAP_RESTORE=true)')
    if story_id is not None:
        s = next((s for s in list_stories(True) if s['story_id'] == story_id), None)
        if not s or not s['pinned']: raise ValueError('that map is not pinned')
        target = story_id
    else:
        target = pinned_target()
        if not target:
            raise ValueError('no pinned map with a captured map file; pin your home map first '
                             '(and switch to it once in the app so it is saved locally)')
    return restore_story(target)


def _maybe_auto_restore(status):
    """S8_AUTO_RESTORE_PINNED: restore the pinned map once the robot is docked again."""
    if not PENDING_RESTORE: return None
    target = PENDING_RESTORE['target']
    if status.get('cleanId') == target or time.time() - PENDING_RESTORE['at'] > AUTO_RESTORE_WINDOW:
        PENDING_RESTORE.clear(); return None
    if not (AUTO_RESTORE_PINNED and ENABLE_RESTORE): return None
    if status.get('mode') not in ('charge', 'fullcharge') or robot_asleep(): return None
    if RESTORE.get('state') == 'sent' and time.time() - RESTORE['at'] < RESTORE_TIMEOUT: return None
    PENDING_RESTORE.clear()  # one attempt per incident; a failure is alerted, not retried
    try:
        r = restore_story(target)
        STATE.log_event('map', f'auto-restored pinned map {target}', source='ha')
        return r
    except (ValueError, OSError) as e:
        log.warning('auto-restore of pinned map %s failed: %s', target, e)
        STATE.log_event('map', f'auto-restore of pinned map {target} failed: {e}', source='ha')
        return None


def ingest(msg):
    with LOCK:
        _resolve_reply(msg)
        return _ingest_locked(msg)


# ---- request/reply over the proxy stream ----------------------------------------
# The proxy assigns its own taskid, so replies are matched by infoType; REPLY_LOCK
# serialises round-trips so only one request per infoType is ever outstanding.
REPLY_LOCK = threading.Lock()
REPLY_COND = threading.Condition()
REPLIES: dict = {}


def _resolve_reply(msg):
    r = (msg.get('data') or {}).get('cmd_response') if isinstance(msg.get('data'), dict) else None
    if r and r.get('infoType'):
        with REPLY_COND:
            REPLIES[str(r['infoType'])] = (time.time(), r.get('result'))
            REPLY_COND.notify_all()
        s8_latency.ack(STATE.log_event, r['infoType'])


def robot_request(info_type, data, timeout=45, auto_wake=False, wakes=False):
    """Send a command and wait for the robot's matching /clean/cmd/response.
    wakes=True: the command contains a start (21005), which wakes a dormant robot itself."""
    if not STATE.current.get('link', {}).get('robot_connected'):
        raise ValueError('robot is not connected to the local proxy')
    if not wakes: ensure_awake(info_type, auto_wake)
    with REPLY_LOCK:
        sent_at = time.time()
        with socket.create_connection((os.environ.get('S8_PROXY','127.0.0.1'),4468),5) as sock:
            sock.sendall(json.dumps({'infoType': info_type, 'data': data}).encode())
        with REPLY_COND:
            ok = REPLY_COND.wait_for(lambda: REPLIES.get(info_type, (0,))[0] >= sent_at, timeout=timeout)
            if not ok:
                if robot_asleep() and info_type not in WORKS_ASLEEP:
                    raise RobotAsleep(ASLEEP_MESSAGE)  # fell asleep mid-request
                raise TimeoutError(f'robot did not answer {info_type} within {timeout}s')
            result = REPLIES[info_type][1] or {}
    if result.get('message') not in (None, 'ok'):
        raise ValueError(f'robot rejected {info_type}: {result.get("message")}')
    return result.get('data') or {}


SCHEDULE_CACHE: dict = {}


def read_schedule():
    data = robot_request('21002', {})
    if not isinstance(data.get('value'), list): raise ValueError('unexpected schedule reply')
    data = dict(data, ids=schedule_ids(data['value']))
    SCHEDULE_CACHE.clear(); SCHEDULE_CACHE.update(data, read_at=time.time())
    return data


def schedule_ids(value):
    """Stable per-schedule ids (HA unique_id), re-matched against the last read (kept in the state DB)."""
    import s8_schedule as ss
    prev = STATE.get_state('schedule_ids').get('records')
    ids, records = ss.assign_ids(prev, value)
    if records != prev: STATE.set_state('schedule_ids', {'records': records})
    return ids


def _schedule_write(current, value, auto_wake):
    """Send the 21001 write. With S8_SCHEDULE_WRITE_DORMANT and a dormant robot, first try it
    without waking (reads work while dormant; writes are untested): accept it if the robot acks
    and a re-read shows the new list; otherwise fall back to the normal gate (auto-wake or fail)."""
    import s8_schedule as ss
    payload = ss.write_payload(current, value)
    if SCHEDULE_WRITE_DORMANT and robot_asleep():
        try:
            robot_request('21001', payload, timeout=SCHEDULE_DORMANT_TIMEOUT, wakes=True)  # no gate
            after = read_schedule()
            # took effect: exactly as sent, or (if the robot normalises entries) changed with the
            # expected entry count
            if after['value'] == value or (after['value'] != current.get('value')
                                           and len(after['value']) == len(value)):
                STATE.log_event('command', 'schedule written while dormant', source='ha')
                return after
            why = 'robot acked but the schedule did not change'
        except (TimeoutError, ValueError, RobotAsleep) as e:
            why = str(e)
        log.warning('schedule write while dormant failed (%s); falling back to auto-wake', why)
        STATE.log_event('command', f'dormant schedule write failed: {why}', source='ha')
    robot_request('21001', payload, auto_wake=auto_wake)
    return read_schedule()


def change_schedule(op, index=None, body=None, auto_wake=False):
    """Read-modify-write the robot's full schedule list, then read it back to confirm.
    Reads work while dormant; the 21001 write is untested while dormant, so it is gated
    (see S8_SCHEDULE_WRITE_DORMANT)."""
    import s8_schedule as ss
    if not ENABLE_COMMANDS: raise PermissionError('robot commands disabled (set S8_ENABLE_COMMANDS=true)')
    with SCHEDULE_WRITE_LOCK:
        current = read_schedule()
        value = ss.apply(current, op, index, body)
        log.warning('schedule %s index=%s body=%s', op, index, body)
        STATE.log_event('command', f'schedule {op}' + (f' #{index}' if index is not None else ''), source='ha', detail=body)
        after = _schedule_write(current, value, auto_wake)
        if len(after['value']) != len(value):
            raise ValueError('robot schedule did not change as expected; re-read shows '
                             f"{len(after['value'])} entries")
        return schedule_view(after)


SCHEDULE_WRITE_LOCK = threading.Lock()
# Opt-in: try schedule writes (21001) on a dormant robot without waking it first, falling back to
# auto-wake (or the asleep error) if it doesn't take. Off until live-tested.
SCHEDULE_WRITE_DORMANT = os.environ.get('S8_SCHEDULE_WRITE_DORMANT', '').lower() == 'true'
SCHEDULE_DORMANT_TIMEOUT = 15


# ---- no-go zones / mop-only zones / virtual walls ------------------------------
ZONE_LOCK = threading.Lock()


def dock_mm(m):
    """Dock position (mm) for a map, learned from the robot's pos while it charges on that map."""
    d = STATE.dock(m.get('cleanId')) if m else None
    return d['pos'] if d else None


def current_zone_map():
    """The active map's latest 20002 push (zones live in its `area`)."""
    m = STATE.get_story(STATE.active_story()) or STATE.get_map()
    if not m: raise ValueError('no map from the robot yet')
    return m


def labelled(story_id, zones):
    """describe() each zone and attach its bridge-side label (if any)."""
    import s8_zones as sz
    labels = STATE.zone_labels(story_id)
    out = []
    for z in zones:
        d = sz.describe(z)
        d['label'] = labels.get(STATE.zone_geom(d['points']))
        out.append(d)
    return out


def list_zones():
    import s8_zones as sz
    m = current_zone_map()
    return {'map_id': m['mapId'], 'story_id': m.get('cleanId'),
            'zones': labelled(m.get('cleanId'), sz.from_map(m.get('area'))),
            'snapshots': STATE.zone_snapshots(m.get('cleanId'))}


def clean_areas(rects, auto_wake=False, force=False):
    """Zone clean: clean only inside the given boxes (app's 21023 extraAreas + reAppointClean).
    Like start, this wakes a dormant robot on its own (it ends with a 21005), so without auto_wake
    it is sent as is. With auto_wake the robot is woken first (start, pause) like other writes,
    so the 21023 half can't be dropped by a dormant robot (untested on the S8 while dormant)."""
    import s8_zones as sz
    if not ENABLE_COMMANDS: raise PermissionError('robot commands disabled (set S8_ENABLE_COMMANDS=true)')
    if not force and STATE.get_state('status').get('mode') not in ('charge', 'fullcharge'):
        problem = wake_safety_problem()
        if problem:
            raise UnsafeStart(f'not starting: {problem}. Starting here could make the robot replace its '
                              'saved map. Put it on the dock or in a mapped room, or send with force=true.')
    m = current_zone_map()
    existing = sz.from_map(m.get('area'))
    first_id = max([z['id'] for z in existing], default=-1) + 1  # app used the next free id
    cmd = sz.clean_areas_command(m['mapId'], rects, first_id=first_id)
    log.warning('zone clean: %d area(s) %s', len(rects), rects)
    STATE.log_event('command', f'zone clean ({len(rects)} area(s))', source='ha', detail={'rects': rects})
    reply = robot_request('30000', cmd, auto_wake=auto_wake, wakes=not auto_wake)
    if not sz.clean_ok(reply):
        raise ValueError(f'robot rejected the zone clean: {json.dumps(reply)[:200]}')
    LAST_COMMAND.clear()
    LAST_COMMAND.update(kind='action', name='clean_areas', infoType='30000', data={'areas': rects},
                        verified=True, at=time.time())
    return {'started': True, 'areas': len(rects)}


def label_zone(zone_id, label):
    import s8_zones as sz
    m = current_zone_map()
    z = next((z for z in sz.from_map(m.get('area')) if z['id'] == zone_id), None)
    if not z: raise ValueError(f'no zone {zone_id}')
    STATE.set_zone_label(m.get('cleanId'), sz.describe(z)['points'], label)
    return list_zones()


def change_zones(op, zone_id=None, kind=None, points=None, rect=None, auto_wake=False, restore=None, label=None):
    """Snapshot current zones, write the new full list (app composite 30000), confirm ok."""
    import s8_zones as sz
    if not ENABLE_COMMANDS: raise PermissionError('robot commands disabled (set S8_ENABLE_COMMANDS=true)')
    ensure_awake('30000', auto_wake)  # before the snapshot: a dormant robot ignores zone writes
    with ZONE_LOCK:
        m = current_zone_map()
        before = sz.from_map(m.get('area'))
        if restore is not None:
            snap = STATE.get_zone_snapshot(restore)
            if not snap or snap['story_id'] != m.get('cleanId'):
                raise ValueError('no such snapshot for the active map')
            after = snap['zones']
        else:
            after = sz.apply(before, op, zone_id=zone_id, kind=kind, points=points, rect=rect)
        sid = STATE.save_zone_snapshot(m.get('cleanId'), m['mapId'], before, reason=op if restore is None else f'restore {restore}')
        log.warning('zones %s id=%s kind=%s -> %d zones (snapshot %s)', op, zone_id, kind, len(after), sid)
        STATE.log_event('command', f'zones {op}' + (f' {kind}' if kind else '') + f' -> {len(after)} zones',
                        source='ha', detail={'snapshot': sid, 'zone_id': zone_id})
        reply = robot_request('30000', sz.write_command(m['mapId'], after), auto_wake=auto_wake)
        if not sz.write_ok(reply):
            raise ValueError(f'robot rejected the zone change: {json.dumps(reply)[:200]}')
        if op == 'add' and label:
            STATE.set_zone_label(m.get('cleanId'), sz.describe(after[-1])['points'], label)
        return {'snapshot': sid, 'zones': labelled(m.get('cleanId'), after),
                'note': 'the map in Home Assistant updates on the robot\'s next map push'}


# ---- rooms (local): names + per-room suction/water/passes + room-clean selection ----
# 360 keeps these in its cloud; the robot fetches them (getAreaSetting) after a 26100 push.
# The proxy (proxy-patches/AreaSetting.py) answers that fetch from the bridge whenever the bridge
# holds overrides for the map, and otherwise records the cloud's answer here. See s8_rooms.py.
ENABLE_ROOMS_LOCAL = os.environ.get('S8_ROOMS_LOCAL', '').lower() == 'true'
# Neither 26100 sent by the bridge has been exercised on the S8 yet; flip after the live test.
ROOMS_VERIFIED = {'areaModify': False, 'start': False}
ROOM_SNAPSHOTS_KEPT = 20


def _rooms_keys(cid):
    return f'rooms_cloud:{cid}', f'rooms_override:{cid}', f'rooms_snapshots:{cid}'


def room_settings(clean_id=None):
    """(map, effective areaSetting, overrides) for a saved map (default: the active one)."""
    import s8_rooms as sr
    m = STATE.get_story(clean_id) if clean_id else current_zone_map()
    cid = clean_id or (m or {}).get('cleanId')
    ck, ok, _ = _rooms_keys(cid)
    cloud, ov = STATE.get_state(ck).get('setting'), STATE.get_state(ok)
    if not m and not cloud: raise ValueError('no map or room settings known for that map')
    return m, sr.build(m, cloud, ov), ov


def rooms_view():
    import s8_rooms as sr
    m, s, ov = room_settings()
    cid = m.get('cleanId')
    ck, _, sk = _rooms_keys(cid)
    return {'story_id': cid, 'map_id': s['mapId'], 'rooms': sr.describe(s), 'active_ids': s['activeIds'],
            'local_override': sr.has_override(ov), 'cloud_copy_at': STATE.get_state(ck).get('at'),
            'snapshots': [{k: v for k, v in x.items() if k != 'overrides'} for x in STATE.get_state(sk).get('list', [])],
            'baseline': _baseline(m, cid), 'room_clean': 'local' if ENABLE_ROOMS_LOCAL else 'area_clean'}


def proxy_area_setting(clean_id, log_it=True):
    """What the proxy returns to the robot for getAreaSetting, or None = let it go to 360."""
    import s8_rooms as sr
    from s8_local import valid_clean_id
    if not valid_clean_id(clean_id): raise ValueError('invalid cleanId')
    if not sr.has_override(STATE.get_state(_rooms_keys(clean_id)[1])): return None
    _, s, _ = room_settings(clean_id)
    env = sr.envelope(s)
    if log_it:
        STATE.log_event('rooms', f'served area settings locally ({len(s["value"])} rooms, active {s["activeIds"]})',
                        source='robot', detail={'cleanId': clean_id})
        _note_area_fetch(clean_id)  # last: wakes the waiting writer
    return env


def record_cloud_area_setting(clean_id, response):
    """Keep the bridge's copy of 360's settings in sync with app edits."""
    import s8_rooms as sr
    from s8_local import valid_clean_id
    if not valid_clean_id(clean_id): raise ValueError('invalid cleanId')
    s = sr.parse_envelope(response)
    ck, ok, _ = _rooms_keys(clean_id)
    with LOCK:  # short DB-only section; shares the sqlite connection with ingest/HTTP
        old = STATE.get_state(ck).get('setting')
        ov, dropped = sr.reconcile(STATE.get_state(ok), old, s)
        STATE.set_state(ck, {'setting': s, 'at': time.time()})
        if dropped:  # the app changed these after us: the app wins
            _store_overrides(clean_id, ov, 'app edit')
    STATE.log_event('rooms', f'recorded cloud area settings ({len(s["value"])} rooms)'
                    + (f'; app edit replaced: {", ".join(dropped)}' if dropped else ''), source='cloud',
                    detail={'cleanId': clean_id, 'activeIds': s.get('activeIds')})
    # 'override': what the robot should get instead of 360's answer (merge mode), or None.
    out = {'recorded': True, 'rooms': len(s['value']), 'dropped': dropped,
           'override': proxy_area_setting(clean_id, log_it=False)}
    _note_area_fetch(clean_id)
    return out


def _baseline(m, cid):
    """Where the settings of rooms HA does not touch come from: 'cloud' (360's copy, recorded by the
    proxy), 'map' (the robot's own map push carries them) or None (only defaults known)."""
    if STATE.get_state(_rooms_keys(cid)[0]).get('setting'): return 'cloud'
    rooms = ((m or {}).get('smartArea') or {}).get('value') or []
    if rooms and all('windMode' in r and 'waterPump' in r for r in rooms): return 'map'
    return None


def _require_baseline(m):
    if not _baseline(m, m.get('cleanId')):
        raise ValueError("the bridge has not seen this map's room settings yet, so writing now would reset "
                         'every other room to defaults. Open the room settings in the 360 app and save once '
                         '(the proxy then records them), then try again.')


def _rooms_gate(what):
    if not ENABLE_COMMANDS: raise PermissionError('robot commands disabled (set S8_ENABLE_COMMANDS=true)')
    if not ENABLE_ROOMS_LOCAL: raise PermissionError('local room settings disabled (set S8_ROOMS_LOCAL=true)')
    if not ROOMS_VERIFIED[what] and not ENABLE_UNVERIFIED:
        raise PermissionError(f'26100 {what} from the bridge has not been verified on the S8 '
                              '(set S8_ENABLE_UNVERIFIED=true to try it)')


def _store_overrides(cid, new_ov, reason):
    """Snapshot the previous overrides (undo), then store the new ones. Returns snapshot id."""
    _, ok, sk = _rooms_keys(cid)
    snaps = STATE.get_state(sk).get('list', [])
    sid = (snaps[0]['id'] + 1) if snaps else 1
    snaps = [{'id': sid, 'taken_at': int(time.time()), 'reason': reason, 'overrides': STATE.get_state(ok)}] + snaps
    STATE.set_state(sk, {'list': snaps[:ROOM_SNAPSHOTS_KEPT]})
    STATE.set_state(ok, new_ov)
    return sid


AREA_FETCH_COND = threading.Condition()
AREA_FETCHES: dict = {}  # cleanId -> time the robot last fetched getAreaSetting (via the proxy)


def _note_area_fetch(clean_id):
    with AREA_FETCH_COND:
        AREA_FETCHES[clean_id] = time.time(); AREA_FETCH_COND.notify_all()


def _send_26100(data, auto_wake=False, wakes=False, ack_timeout=20, fetch_timeout=20):
    """Send a 26100 push the way the cloud does and confirm it took effect: the robot acks
    {"code": 0} and then fetches getAreaSetting through the proxy. Returns
    {'ack': reply|None, 'fetched': bool}. Raises if the robot neither acked nor fetched."""
    import s8_rooms as sr
    cid = data['cleanid']; sent_at = time.time()
    try:
        reply = robot_request('26100', data, timeout=ack_timeout, auto_wake=auto_wake, wakes=wakes)
        if not sr.ack_ok(reply): raise ValueError(f'robot rejected 26100 {data["cmd"]}: {json.dumps(reply)[:200]}')
    except TimeoutError:
        reply = None  # the ack may not come back as a cmd_response; the fetch is the real proof
    with AREA_FETCH_COND:
        fetched = AREA_FETCH_COND.wait_for(lambda: AREA_FETCHES.get(cid, 0) >= sent_at, timeout=fetch_timeout)
    if reply is None and not fetched:
        raise TimeoutError(f'robot neither acknowledged 26100 {data["cmd"]} nor fetched its room settings')
    return {'ack': reply, 'fetched': fetched}


def _send_area_modify(m, auto_wake):
    import s8_rooms as sr
    return _send_26100(sr.modify_command(m['cleanId'], m['mapId']), auto_wake=auto_wake)


def change_room(room_id, name=None, suction=None, water=None, passes=None, auto_wake=False):
    import s8_rooms as sr
    _rooms_gate('areaModify')
    with LOCK:  # short DB-only section; shares the sqlite connection with ingest/HTTP
        m, s, ov = room_settings()
        _require_baseline(m)
        new_ov = sr.apply_change(ov, s, room_id, name=name, suction=suction, water=water, passes=passes)
        sr.build(m, STATE.get_state(_rooms_keys(m['cleanId'])[0]).get('setting'), new_ov)  # validate first
        sid = _store_overrides(m['cleanId'], new_ov, f'room {room_id}')
        changes = {k: v for k, v in (('name', name), ('suction', suction), ('water', water), ('passes', passes))
                   if v is not None}
        log.warning('room %s change %s (snapshot %s)', room_id, changes, sid)
        STATE.log_event('command', f'room {room_id} settings ' + ', '.join(f'{k}={v}' for k, v in changes.items()),
                        source='ha', detail={'snapshot': sid, 'room': room_id, **changes})
    # Outside LOCK: the robot's fetch comes back through the proxy endpoints, which take LOCK.
    sent = _send_area_modify(m, auto_wake)
    return dict(rooms_view(), snapshot=sid, robot_fetched=sent['fetched'],
                note="the map in Home Assistant updates on the robot's next map push")


def restore_rooms(snapshot=None, auto_wake=False):
    """Undo: put back the overrides from a snapshot (default: the latest). An empty snapshot
    hands the map back to 360's cloud copy."""
    _rooms_gate('areaModify')
    with LOCK:  # short DB-only section; shares the sqlite connection with ingest/HTTP
        m = current_zone_map()
        snaps = STATE.get_state(_rooms_keys(m['cleanId'])[2]).get('list', [])
        snap = next((x for x in snaps if snapshot is None or x['id'] == snapshot), None)
        if not snap: raise ValueError('no such room-settings snapshot for the active map')
        sid = _store_overrides(m['cleanId'], snap['overrides'], f"restore {snap['id']}")
        STATE.log_event('command', f"room settings restored from snapshot {snap['id']}", source='ha',
                        detail={'snapshot': sid})
    sent = _send_area_modify(m, auto_wake)
    return dict(rooms_view(), snapshot=sid, robot_fetched=sent['fetched'])


def clean_rooms(rooms, auto_wake=False, force=False):
    """Room clean the app's way: set activeIds, then 26100 start (robot fetches getAreaSetting)."""
    import s8_rooms as sr
    _rooms_gate('start')
    if not STATE.current.get('link', {}).get('robot_connected'):
        raise ValueError('robot is not connected to the local proxy')
    if not force and STATE.get_state('status').get('mode') not in ('charge', 'fullcharge'):
        problem = wake_safety_problem()
        if problem:
            STATE.log_event('command', f'room clean refused: {problem}', source='ha')
            raise UnsafeStart(f'not starting: {problem}. Starting here could make the robot replace its '
                              'saved map. Put it on the dock or in a mapped room, or send with force=true.')
    with LOCK:  # short DB-only section; shares the sqlite connection with ingest/HTTP
        m, s, ov = room_settings()
        _require_baseline(m)
        new_ov = sr.select_rooms(ov, s, rooms)
        sid = _store_overrides(m['cleanId'], new_ov, f'select rooms {new_ov["activeIds"]}')
        STATE.log_event('command', f'room clean {new_ov["activeIds"]}', source='ha',
                        detail={'rooms': new_ov['activeIds'], 'snapshot': sid})
        log.warning('room clean (local): %s', new_ov['activeIds'])
    # Like 21005, a start wakes a dormant robot itself (unverified for 26100).
    sent = _send_26100(sr.start_command(m['cleanId']), auto_wake=auto_wake, wakes=True)
    LAST_COMMAND.clear()
    LAST_COMMAND.update(kind='action', name='clean_rooms', infoType='26100', data={'rooms': new_ov['activeIds']},
                        verified=ROOMS_VERIFIED['start'], at=time.time())
    return {'started': True, 'rooms': new_ov['activeIds'], 'robot_fetched': sent['fetched']}


def schedule_view(data=None):
    import s8_schedule as ss
    data = data or SCHEDULE_CACHE
    if not data: return None
    value = data.get('value') or []
    ids = data.get('ids') or schedule_ids(value)
    return {'time_zone': data.get('timeZone'), 'read_at': data.get('read_at'),
            'entries': [dict(ss.describe(i, e), id=ids[i]) for i, e in enumerate(value)]}


# A pause can arrive before its app/HA command on the proxy stream. Defer inference
# briefly, then inspect the recorded commands; never treat a plain pause as proof of a fault.
PAUSE_GRACE_SECONDS = 20
PAUSE_COMMAND_SECONDS = 300
PAUSE_ALERT_CODE = -4
PAUSE_PENDING = [0]


def _pause_explained(since, until):
    # A pause from the previous run must not excuse a new cleaning incident.
    start = STATE.db.execute(
        "SELECT MAX(at) FROM events WHERE kind='mode' AND summary LIKE '% -> sweep%' AND at <= ?",
        (since,)).fetchone()[0]
    lower = start if start is not None else since - PAUSE_COMMAND_SECONDS
    for source, summary, detail in STATE.db.execute(
            "SELECT source,summary,detail FROM events WHERE kind='command' AND at BETWEEN ? AND ?",
            (lower, until)):
        if source == 'ha' and (summary.startswith('action pause') or
                               summary.startswith('auto-wake (start_pause)')):
            return True
        if source == 'cloud' and summary == 'app/cloud sent 21017':
            try:
                if json.loads(detail or '{}').get('cmd') == 'pause':
                    return True
            except (ValueError, AttributeError):
                pass
    return False


def _finish_unexplained_pause(token, at):
    with LOCK:
        if token != PAUSE_PENDING[0] or STATE.get_state('status').get('mode') != 'pause':
            return
        PAUSE_PENDING[0] += 1  # resolve this incident only once
        if _pause_explained(at, time.time()):
            return
        # Faults may be reported in a separate push before or after the mode switch.
        if any((a['source'] == 'errorState' or
                (a['source'] == 'notice' and a['category'] not in ('other', 'battery')))
               and a['raised_at'] >= at - PAUSE_COMMAND_SECONDS for a in STATE.alert_history(30)):
            return
        alert = STATE._raise('inferred', PAUSE_ALERT_CODE, {'mode': 'pause', 'previous_mode': 'sweep'})
        if alert:
            alert['message'] = 'Cleaning stopped unexpectedly and the robot paused. Check whether it is stuck.'
            alert['category'] = 'stuck'
            STATE.db.execute('UPDATE alerts SET message=?, category=?, cleared_at=? WHERE id=?',
                             (alert['message'], alert['category'], alert['raised_at'], alert['id']))
            STATE.db.commit()
            STATE.log_event('alert', alert['message'], source='robot',
                            detail={'code': alert['code'], 'src': alert['source']})
            publish_alert(alert)


# Long-poll subscribers (Home Assistant) waiting for new alerts.
ALERT_COND = threading.Condition()
ALERT_SEQ = [0]
ALERT_LOG: list = []  # recent (seq, alert) pairs, bounded


def publish_alert(alert):
    log.warning('robot alert: [%s %s] %s', alert['source'], alert['code'], alert['message'])
    with ALERT_COND:
        ALERT_SEQ[0] += 1
        ALERT_LOG.append((ALERT_SEQ[0], alert)); del ALERT_LOG[:-100]
        ALERT_COND.notify_all()


def wait_alerts(after, timeout):
    """Return alerts with seq > after, waiting up to timeout seconds for one."""
    with ALERT_COND:
        if after > ALERT_SEQ[0]: after = 0  # bridge restarted; resync
        ALERT_COND.wait_for(lambda: ALERT_SEQ[0] > after, timeout=timeout)
        return ALERT_SEQ[0], [dict(a, seq=s) for s, a in ALERT_LOG if s > after]


def _ingest_locked(msg):
    data = msg.get('data') or msg.get('cache') or {}
    if not isinstance(data, dict): return
    # Commands from the 360 cloud/app (proxy forwards them with origin=server).
    if msg.get('origin') == 'server' and data.get('infoType') and 'cmd_response' not in data:
        _log_cloud_command(data)
    # Replies to our own 20001 status requests carry a full status: treat them as status.
    r = data.get('cmd_response')
    if isinstance(r, dict) and isinstance(r.get('result'), dict) and r['result'].get('infoType') == 20001 \
            and isinstance(r['result'].get('data'), dict):
        data = r['result']
    info = data.get('infoType')
    if info == 20001 and isinstance(data.get('data'),dict):
        st = data['data']
        old = STATE.get_state('status')
        if old.get('mode') != st.get('mode') or any(
                str(c).lstrip('-').isdigit() and int(c) != 0 for c in st.get('errorState') or []):
            PAUSE_PENDING[0] += 1  # cancel only on a new mode or a reported fault
        if old.get('mode') == 'sweep' and st.get('mode') == 'pause' and not any(
                str(c).lstrip('-').isdigit() and int(c) != 0
                for c in (old.get('errorState') or []) + (st.get('errorState') or [])):
            timer = threading.Timer(PAUSE_GRACE_SECONDS, _finish_unexplained_pause,
                                    args=(PAUSE_PENDING[0], time.time()))
            timer.daemon = True
            timer.start()
        if (old.get('mode'), old.get('subMode')) != (st.get('mode'), st.get('subMode')):
            STATE.log_event('mode', f"{old.get('mode')} -> {st.get('mode')}"
                            + (f" ({st.get('subMode')})" if st.get('subMode') not in (None, 'null') else ''),
                            source='robot', detail={k: st.get(k) for k in ('mode','subMode','pos','elec','cleanId','errorState')})
        s8_latency.status(STATE.log_event, st.get('mode'), st.get('subMode'))
        STATE.update_status(st)
        STATE.current['status_at'] = time.time()
        _check_map_change(st)
        _maybe_auto_restore(st)
        for a in STATE.track_status_alerts(st):
            STATE.log_event('alert', a['message'], source='robot', detail={'code': a['code'], 'src': a['source']})
            publish_alert(a)
    elif info == 20003 and isinstance(data.get('data'),dict):
        a = STATE.track_notice(data['data'])
        if a:
            STATE.log_event('notice', a['message'], source='robot', detail={'code': a['code']})
            publish_alert(a)
    elif info == 20002 and isinstance(data.get('data'),dict):
        try:
            STATE.put_map(data['data'])
            STATE.set_state('map_id', {'map_id': data['data']['mapId']})
        except (KeyError, ValueError) as e:
            log.warning('Ignoring invalid map: %s', e)
    if isinstance(data.get('materialStatus'),dict):
        STATE.update_material(data['materialStatus'])
    STATE.current['link'] = {key:msg.get(key) for key in ('robot_connected','cloud_connected')}


CLOUD_QUIET = {'21006', '21011', '21015', '21034', '21002', '21019', '20001', '21014'}  # polls/heartbeats


def _log_cloud_command(data):
    """Log commands that arrived from 360's cloud (i.e. the Android app), not from us."""
    it = str(data.get('infoType'))
    payload = data.get('data')
    if isinstance(payload, str):
        try: payload = json.loads(payload)
        except ValueError: payload = {'raw': payload[:200]}
    if it in CLOUD_QUIET: return
    if it == '30000' and isinstance(payload, dict) and \
            {str(c.get('infoType')) for c in payload.get('cmds', []) if isinstance(c, dict)} <= CLOUD_QUIET:
        return
    if it == '21025' and isinstance(payload, dict) and payload.get('cmd') == 'changeMap':
        STATE.map_switch_expected(payload.get('cleanId'))  # app-initiated map change: not a replacement
    if isinstance(payload, dict):  # never keep signed download URLs
        payload = {k: (v.split('?')[0] if isinstance(v, str) and 'Signature=' in v else v) for k, v in payload.items()}
    STATE.log_event('command', f'app/cloud sent {it}', source='cloud', detail=payload)


MAP_ALERT_CODE = {'lost': -2, 'new_map': -3}


def _check_map_change(status):
    ch = STATE.check_map_change(status)
    if not ch: return
    STATE.log_event('map', f"active map {ch['from'] or '(none)'} -> {ch['to'] or '(none)'} [{ch['kind']}]",
                    source='robot', detail=ch)
    if ch['kind'] not in MAP_ALERT_CODE: return
    prev = ch['from']
    files = story_files()
    restorable = prev in files
    STATE.set_state('last_map_loss', {'from': prev, 'to': ch['to'], 'kind': ch['kind'], 'at': time.time()})
    target = STATE.pinned_restore_target(set(files), from_id=prev)
    msg = ('The robot lost its map (no map loaded); its last map was replaced or dropped.'
           if ch['kind'] == 'lost' else
           'The robot started a NEW map and is no longer using the saved one.')
    if target:
        name = next((s['name'] for s in list_stories(True) if s['story_id'] == target), target)
        msg += (f' Restore your pinned map "{name}" ({target}): put the robot on the dock, then use '
                's8_local.restore_pinned_map (bridge: POST /api/stories/pinned/restore).')
        if AUTO_RESTORE_PINNED and ENABLE_RESTORE:
            msg += ' Auto-restore is on: the bridge will restore it once the robot is docked.'
            PENDING_RESTORE.clear(); PENDING_RESTORE.update(target=target, at=time.time(), kind=ch['kind'])
    else:
        msg += (' Restore the previous map from the multi-story map list (it was saved locally).'
                if restorable else ' The previous map is not saved locally; restore it from the 360 app.')
        msg += ' Tip: pin your home map so the bridge can tell you exactly which map to restore.'
    raw = {'from': prev, 'to': ch['to'], 'restore_target': target}
    alert = STATE._raise('inferred', MAP_ALERT_CODE[ch['kind']], raw)
    if alert:
        alert['message'] = msg
        alert['restore_target'] = target
        STATE.db.execute('UPDATE alerts SET message=?, category=? WHERE id=?', (msg, 'lost', alert['id']))
        STATE.db.execute('UPDATE alerts SET cleared_at=? WHERE id=?', (alert['raised_at'], alert['id']))
        STATE.db.commit()
        alert['category'] = 'lost'
        publish_alert(alert)


def status_poller():
    """When the robot is docked it can go quiet for many minutes (no 20001 pushes), which
    leaves HA's status and the learned dock position stale. Ask for status (20001, read-only,
    answered even while dormant) whenever nothing has arrived for STATUS_POLL seconds."""
    every = int(os.environ.get('S8_STATUS_POLL', '120'))
    while True:
        time.sleep(15)
        try:
            if not STATE.current.get('link', {}).get('robot_connected'): continue
            last = STATE.current.get('status_at', 0)
            if time.time() - last >= every:
                _raw_send('20001', {})
                STATE.current['status_at'] = time.time()  # don't hammer if no reply
        except OSError as e:
            log.debug('status poll failed: %s', e)


# ---- live cleaning path (21011) ----------------------------------------------------
# While the robot works, poll its path (read-only, the app does the same every few seconds),
# fetching only new 1024-point pages. Robot round-trips never run under LOCK; robot_request
# already serialises everything (REPLY_LOCK), so this just takes turns with other requests.
from s8_local import ACTIVE as _ACTIVE_MODES  # noqa: E402
from s8_path import PathTracker, downsample  # noqa: E402

PATH = PathTracker()
PATH_MODES = set(_ACTIVE_MODES) | {'pause', 'backcharge', 'goCharge', 'recharge'}
PATH_POLL = float(os.environ.get('S8_PATH_POLL', '4'))
CARD_PATH_POINTS = 1500


def path_mode_active(status=None):
    return (status or STATE.get_state('status')).get('mode') in PATH_MODES


def _request_path_page(start):
    return robot_request('21011', {'startPos': int(start), 'userId': '0', 'mask': 0}, timeout=15)


def _save_runs(runs):
    for run in runs:
        if not run: continue
        with LOCK: STATE.save_path_run(run)
        log.info('cleaning path %s saved (%d points)', run['path_id'], len(run['points']))


def path_tick(request=None):
    """One poller step. Returns 'polled', 'finished' or 'idle'."""
    request = request or _request_path_page
    st = STATE.get_state('status')
    connected = STATE.current.get('link', {}).get('robot_connected')
    if path_mode_active(st):
        if not connected: return 'idle'
        try: _save_runs(PATH.poll(request, story_id=st.get('cleanId')))
        except (ValueError, TimeoutError, OSError, RobotAsleep) as e:
            log.debug('path poll failed: %s', e)
        return 'polled'
    if PATH.path_id is None: return 'idle'
    # The run ended (docked/idle): pick up the last points, then persist and reset.
    if connected:
        try: _save_runs(PATH.poll(request, story_id=st.get('cleanId')))
        except (ValueError, TimeoutError, OSError, RobotAsleep) as e:
            log.debug('final path poll failed: %s', e)
    _save_runs([PATH.finish()])
    return 'finished'


def path_poller():
    while True:
        # Paused runs change rarely: poll them less often.
        paused = STATE.get_state('status').get('mode') == 'pause'
        time.sleep(max(PATH_POLL * 4, 15) if paused else max(PATH_POLL, 1))
        try: path_tick()
        except Exception:  # never let the thread die
            log.exception('path poller error')


def path_view(max_points=None):
    """Current run (if any), last finished run for the active map, and the robot."""
    st = STATE.get_state('status')
    cur = PATH.view(max_points)
    last = STATE.last_path_run(st.get('cleanId') or None) or STATE.last_path_run()
    if last and max_points: last['points'] = downsample(last['points'], max_points)
    return {'active': path_mode_active(st) and cur is not None, 'current': cur, 'last': last,
            'robot': {'pos': st.get('pos'), 'phi': st.get('phi'), 'mode': st.get('mode')}}


def card_path():
    """Compact path for the map card: the live run while cleaning, else the last run."""
    v = path_view(CARD_PATH_POINTS)
    run = v['current'] if v['current'] and v['current']['points'] else v['last']
    if not run: return None
    return {'path_id': run['path_id'], 'active': bool(v['active'] and run is v['current']),
            'total': run.get('total'), 'points': run['points']}


def socket_reader():
    """Reconnect to the proxy. Never transmit a command to the robot except the read-only
    status poll below.
    The proxy only writes when the robot reports something; a quiet robot (docked, status
    interval long) is not a dead stream, so a read timeout just means "nothing new"."""
    while True:
        try:
            with socket.create_connection((os.environ.get('S8_PROXY','127.0.0.1'),4468),5) as sock:
                sock.settimeout(60); log.info('proxy control stream connected')
                STATE.current['proxy_stream'] = True
                buffer = b''
                while True:
                    try:
                        chunk = sock.recv(65536)
                    except socket.timeout:
                        continue  # idle, not broken
                    if not chunk: break
                    buffer += chunk
                    while len(buffer)>=4:
                        if buffer[:2]!=b'\x16\x16': raise ValueError('invalid control frame')
                        n = struct.unpack('>H',buffer[2:4])[0]
                        if len(buffer)<n+4: break
                        ingest(json.loads(buffer[4:4+n])); buffer=buffer[4+n:]
        except (OSError, ValueError, json.JSONDecodeError) as e:
            log.warning('proxy stream lost: %s', e)
            STATE.current['proxy_stream'] = False
            STATE.current['link'] = {'robot_connected':False,'cloud_connected':False}
        time.sleep(5)


class API(BaseHTTPRequestHandler):
    def auth(self):
        # If bound to loopback without token, only local processes may call.
        if TOKEN is None: return self.client_address[0] in ('127.0.0.1','::1')
        import hmac
        return hmac.compare_digest(self.headers.get('Authorization',''), 'Bearer '+TOKEN)

    def reply(self, status, body, content_type='application/json'):
        if not isinstance(body,bytes): body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        # Liveness for watchdogs: no auth, no LOCK, booleans only.
        if urlsplit(self.path).path == '/api/health':
            return self.reply(200,{'ok':True,'proxy_stream':bool(STATE.current.get('proxy_stream')),
                                   'robot_connected':bool(STATE.current.get('link',{}).get('robot_connected'))})
        # Long-poll must not hold LOCK (it would block ingest and other requests).
        if urlsplit(self.path).path == '/api/schedule':
            if not self.auth(): return self.reply(401,{'error':'unauthorized'})
            fresh = parse_qs(urlsplit(self.path).query).get('refresh',['0'])[0] == '1'
            try:
                if fresh or not SCHEDULE_CACHE or time.time() - SCHEDULE_CACHE.get('read_at',0) > 300:
                    read_schedule()
            except (ValueError, TimeoutError, OSError, RobotAsleep) as e:
                if not SCHEDULE_CACHE: return self.reply(503,{'error':str(e)})
                return self.reply(200,dict(schedule_view() or {},stale=True,error=str(e)))
            return self.reply(200,schedule_view())
        if urlsplit(self.path).path == '/api/alerts/wait':
            if not self.auth(): return self.reply(401,{'error':'unauthorized'})
            q = parse_qs(urlsplit(self.path).query)
            try:
                after = int(q.get('after',['0'])[0]); timeout = min(max(float(q.get('timeout',['30'])[0]),0),55)
            except ValueError: return self.reply(400,{'error':'bad after/timeout'})
            seq, alerts = wait_alerts(after, timeout)
            return self.reply(200,{'seq':seq,'alerts':alerts})
        with LOCK:
            return self._get_locked()

    def _get_locked(self):
        if not self.auth(): return self.reply(401,{'error':'unauthorized'})
        path = urlsplit(self.path).path
        try:
            if path == '/api/status':
                return self.reply(200,{'status':STATE.get_state('status'),
                                       'link':STATE.current.get('link',{'robot_connected':False}),
                                       'active_map':STATE.get_state('map_id').get('map_id'),
                                       'active_story':STATE.active_story(),
                                       'map_restore':restore_progress(),
                                       'map_restore_enabled':ENABLE_RESTORE,
                                       'pinned_map':pinned_target(),
                                       'auto_restore_pinned':AUTO_RESTORE_PINNED,
                                       'commands_enabled':ENABLE_COMMANDS,
                                       'asleep':robot_asleep(),
                                       'unverified_enabled':ENABLE_UNVERIFIED,
                                       'rooms_local_enabled':ENABLE_ROOMS_LOCAL,
                                       'last_command':LAST_COMMAND or None})
            if path == '/api/stories':
                q=parse_qs(urlsplit(self.path).query)
                return self.reply(200,list_stories(show_all=q.get('all',['0'])[0] in ('1','true')))
            if path.startswith('/api/stories/') and path.endswith('/revisions'):
                cid=path[len('/api/stories/'):-len('/revisions')]
                from s8_local import valid_clean_id
                if not valid_clean_id(cid): return self.reply(404,{'error':'not found'})
                return self.reply(200,STATE.story_revisions(cid))
            if path == '/api/zones': return self.reply(200,list_zones())
            if path == '/api/events':
                q=parse_qs(urlsplit(self.path).query)
                return self.reply(200,STATE.events(since=q.get('since',[None])[0],limit=q.get('limit',['200'])[0],
                                                   kind=q.get('kind',[None])[0]))
            if path == '/api/card':
                # Everything the interactive map card needs in one call.
                import s8_zones as sz
                m = current_zone_map()
                meta = map_metadata(m)
                status = STATE.get_state('status')
                return self.reply(200, {
                    'story_id': m.get('cleanId'), 'map_id': m['mapId'], 'frame': map_frame(m),
                    'rooms': [{'id': r['id'], 'name': r['name'], 'points': r['vertexs']} for r in meta['rooms']],
                    'zones': labelled(m.get('cleanId'), sz.from_map(m.get('area'))),
                    'dock': dock_mm(m),  # [x, y] mm, learned from the robot's pos while charging
                    'robot': {'pos': status.get('pos'), 'phi': status.get('phi'), 'mode': status.get('mode')},
                    'cleaning': path_mode_active(status),
                    'path': card_path(),  # {path_id, active, total, points: [[x, y] mm]} or None
                    'snapshots': STATE.zone_snapshots(m.get('cleanId'), limit=5)})
            if path == '/api/path':
                q = parse_qs(urlsplit(self.path).query)
                mx = int(q.get('max', ['0'])[0] or 0)
                return self.reply(200, path_view(mx if mx > 0 else None))
            if path == '/api/card/floor.png':
                m = current_zone_map()
                return self.reply(200, render_map(m, scale=2, overlays=False), 'image/png')
            if path == '/api/alerts':
                limit=int(parse_qs(urlsplit(self.path).query).get('limit',['50'])[0])
                return self.reply(200,{'active':STATE.active_alerts(),'history':STATE.alert_history(limit),
                                       'seq':ALERT_SEQ[0]})
            if path.startswith('/api/stories/') and path.endswith('.png'):
                cid=path[len('/api/stories/'):-4]
                m=STATE.get_story(cid)
                if not m: return self.reply(404,{'error':'story map not seen yet'})
                return self.reply(200,render_map(m,dock_mm=dock_mm(m)),'image/png')
            if path == '/api/maps': return self.reply(200,STATE.maps())
            if path == '/api/materials': return self.reply(200,STATE.materials())
            if path == '/api/history':
                limit=parse_qs(urlsplit(self.path).query).get('limit',['50'])[0]
                return self.reply(200,STATE.history(limit))
            if path == '/api/rooms/settings': return self.reply(200,rooms_view())
            if path == '/api/proxy/area_setting':
                # Called by the proxy (AreaSetting.py) when the robot fetches getAreaSetting.
                # 200 + the cloud envelope = answer the robot with this; 204 = forward to 360.
                cid=parse_qs(urlsplit(self.path).query).get('cleanId',[''])[0]
                env=proxy_area_setting(cid)
                if env is None:
                    self.send_response(204); self.send_header('Cache-Control','no-store'); self.end_headers()
                    return
                return self.reply(200,env)
            if path == '/api/rooms':
                m = STATE.get_story(STATE.active_story()) or STATE.get_map()
                if not m: return self.reply(404,{'error':'no map yet'})
                try:  # names as the robot will get them (an HA rename shows before the next map push)
                    return self.reply(200,[{'id':r['id'],'name':r['name']} for r in rooms_view()['rooms']])
                except (KeyError,ValueError,TypeError):
                    return self.reply(200,[{'id':r['id'],'name':r['name']} for r in map_metadata(m)['rooms']])
            if path.startswith('/api/maps/') and path.endswith('/revisions'):
                part=path[len('/api/maps/'):-len('/revisions')].strip('/')
                if not part.isdigit(): return self.reply(404,{'error':'not found'})
                return self.reply(200,STATE.revisions(int(part)))
            if path.startswith('/api/revisions/'):
                part=path[len('/api/revisions/'):]
                if not part.endswith(('.json','.png')): return self.reply(404,{'error':'not found'})
                rid,ext=part.rsplit('.',1)
                if not rid.isdigit(): return self.reply(404,{'error':'not found'})
                snapshot=STATE.get_revision(int(rid))
                if not snapshot: return self.reply(404,{'error':'revision not found'})
                if ext=='png': return self.reply(200,render_map(snapshot,dock_mm=dock_mm(snapshot)),'image/png')
                return self.reply(200,snapshot)
            if path.startswith('/api/maps/'):
                part=path[len('/api/maps/'):]
                suffix='.png' if part.endswith('.png') else '.json'
                if part not in ('current'+suffix,) and (not part.endswith(suffix) or not part[:-len(suffix)].isdigit()):
                    return self.reply(404,{'error':'not found'})
                mid = None if part.startswith('current') else int(part[:-len(suffix)])
                m=STATE.get_map(mid)
                if not m: return self.reply(404,{'error':'map not found'})
                if suffix=='.png': return self.reply(200,render_map(m,dock_mm=dock_mm(m)),'image/png')
                return self.reply(200,map_metadata(m))
            return self.reply(404,{'error':'not found'})
        except (KeyError,ValueError) as e:
            return self.reply(400,{'error':str(e)})

    def do_POST(self):
        path = urlsplit(self.path).path
        if path.startswith('/api/command/') or path.startswith('/api/setting/'):
            return self._command(path)
        if path.startswith('/api/zones/') or path == '/api/clean_areas':  # robot round-trip: no LOCK
            if not self.auth(): return self.reply(401,{'error':'unauthorized'})
            parts = path.split('/')[3:]  # add | <id>/delete | <id>/label | clear | restore/<snapshot>
            try:
                n=min(int(self.headers.get('Content-Length',0) or 0),8192)
                body=json.loads(self.rfile.read(n) or b'{}') if n else {}
                if not isinstance(body,dict): raise ValueError('body must be an object')
                wake=bool(body.pop('auto_wake',False))
                if path == '/api/clean_areas':
                    rects=body.get('rects')
                    if not isinstance(rects,list): raise ValueError('rects must be a list of [x1, y1, x2, y2]')
                    return self.reply(202,clean_areas(rects,auto_wake=wake,force=bool(body.get('force'))))
                if parts == ['add']:
                    return self.reply(200,change_zones('add',kind=body.get('type'),points=body.get('points'),
                                                       rect=body.get('rect'),auto_wake=wake,label=body.get('label')))
                if len(parts) == 2 and parts[0].isdigit() and parts[1] == 'label':
                    return self.reply(200,label_zone(int(parts[0]),body.get('label','')))
                if parts == ['clear']:
                    if body.get('confirm') is not True: raise ValueError('clear needs {"confirm": true}')
                    return self.reply(200,change_zones('clear',auto_wake=wake))
                if len(parts) == 2 and parts[0].isdigit() and parts[1] == 'delete':
                    return self.reply(200,change_zones('delete',zone_id=int(parts[0]),auto_wake=wake))
                if len(parts) == 2 and parts[0] == 'restore' and parts[1].isdigit():
                    return self.reply(200,change_zones('restore',restore=int(parts[1]),auto_wake=wake))
                return self.reply(404,{'error':'not found'})
            except UnsafeStart as e: return self.reply(409,{'error':str(e),'unsafe_start':True})
            except RobotAsleep as e: return self.reply(409,{'error':str(e),'asleep':True})
            except PermissionError as e: return self.reply(403,{'error':str(e)})
            except (ValueError,json.JSONDecodeError) as e: return self.reply(400,{'error':str(e)})
            except (TimeoutError,OSError) as e: return self.reply(503,{'error':str(e)})
        if path.startswith('/api/rooms/'):  # robot round-trips: no LOCK
            if not self.auth(): return self.reply(401,{'error':'unauthorized'})
            parts = path.split('/')[3:]  # clean | <id> | restore[/<snapshot>]
            try:
                n=min(int(self.headers.get('Content-Length',0) or 0),4096)
                body=json.loads(self.rfile.read(n) or b'{}') if n else {}
                if not isinstance(body,dict): raise ValueError('body must be an object')
                wake=bool(body.pop('auto_wake',False))
                if parts == ['clean']:
                    return self.reply(202,clean_rooms(body.get('rooms'),auto_wake=wake,force=bool(body.get('force'))))
                if parts == ['restore'] or (len(parts) == 2 and parts[0] == 'restore' and parts[1].isdigit()):
                    return self.reply(200,restore_rooms(int(parts[1]) if len(parts) == 2 else None,auto_wake=wake))
                if len(parts) == 1 and parts[0].isdigit():
                    unknown=set(body)-{'name','suction','water','passes'}
                    if unknown: raise ValueError(f'unknown field(s): {sorted(unknown)}')
                    return self.reply(200,change_room(int(parts[0]),auto_wake=wake,**body))
                return self.reply(404,{'error':'not found'})
            except UnsafeStart as e: return self.reply(409,{'error':str(e),'unsafe_start':True})
            except RobotAsleep as e: return self.reply(409,{'error':str(e),'asleep':True})
            except PermissionError as e: return self.reply(403,{'error':str(e)})
            except (ValueError,json.JSONDecodeError) as e: return self.reply(400,{'error':str(e)})
            except (TimeoutError,OSError) as e: return self.reply(503,{'error':str(e)})
        if path.startswith('/api/schedule/'):  # blocks on robot round-trips: no LOCK
            if not self.auth(): return self.reply(401,{'error':'unauthorized'})
            parts = path.split('/')[3:]  # add | <index>/update | <index>/delete | dnd
            try:
                n=min(int(self.headers.get('Content-Length',0) or 0),4096)
                body=json.loads(self.rfile.read(n) or b'{}') if n else {}
                if not isinstance(body,dict): raise ValueError('body must be an object')
                wake = bool(body.pop('auto_wake', False))
                if parts == ['add']: return self.reply(200,change_schedule('add',body=body,auto_wake=wake))
                if parts == ['dnd']: return self.reply(200,change_schedule('set_dnd',body=body,auto_wake=wake))
                if len(parts) == 2 and parts[0].isdigit() and parts[1] in ('update','delete'):
                    return self.reply(200,change_schedule(parts[1],int(parts[0]),body,auto_wake=wake))
                return self.reply(404,{'error':'not found'})
            except RobotAsleep as e: return self.reply(409,{'error':str(e),'asleep':True})
            except PermissionError as e: return self.reply(403,{'error':str(e)})
            except (ValueError,json.JSONDecodeError) as e: return self.reply(400,{'error':str(e)})
            except (TimeoutError,OSError) as e: return self.reply(503,{'error':str(e)})
        with LOCK:
            return self._post_locked()

    def do_DELETE(self):
        """DELETE /api/stories/<id>: forget the bridge's metadata/copies for a saved map. Never
        deletes captured map files (the map stays restorable, listed with ?all=1)."""
        with LOCK:
            if not self.auth(): return self.reply(401,{'error':'unauthorized'})
            path=urlsplit(self.path).path
            if not path.startswith('/api/stories/'): return self.reply(404,{'error':'not found'})
            cid=path[len('/api/stories/'):]
            try: STATE.forget_story(cid, extra_files=story_file_ids())
            except ValueError as e:
                return self.reply(404 if str(e)=='unknown story' else 409,{'error':str(e)})
            STATE.log_event('map', f'forgot map {cid} (captured files kept)', source='ha')
            return self.reply(200,{'story_id':cid,'forgotten':True})

    def _command(self, path):
        """Robot command/setting. Not under LOCK: auto-wake can block ~75 s."""
        if not self.auth(): return self.reply(401,{'error':'unauthorized'})
        kind='action' if path.startswith('/api/command/') else 'setting'
        name=path.rsplit('/',1)[1]
        try:
            n=min(int(self.headers.get('Content-Length',0) or 0),4096)
            body=json.loads(self.rfile.read(n) or b'{}') if n else {}
            if not isinstance(body,dict): raise ValueError('body must be an object')
            return self.reply(202,send_command(kind,name,body))
        except UnsafeStart as e: return self.reply(409,{'error':str(e),'unsafe_start':True})
        except RobotAsleep as e: return self.reply(409,{'error':str(e),'asleep':True})
        except PermissionError as e: return self.reply(403,{'error':str(e)})
        except (ValueError,json.JSONDecodeError) as e: return self.reply(400,{'error':str(e)})
        except OSError as e: return self.reply(503,{'error':f'proxy unavailable: {e}'})

    def _post_locked(self):
        if not self.auth(): return self.reply(401,{'error':'unauthorized'})
        path=urlsplit(self.path).path
        if path.startswith('/api/stories/') and path.endswith('/name'):
            cid=path[len('/api/stories/'):-len('/name')]
            try:
                body=json.loads(self.rfile.read(min(int(self.headers.get('Content-Length',0)),1024)) or b'{}')
                STATE.rename_story(cid, body.get('name',''))
            except (ValueError, json.JSONDecodeError) as e: return self.reply(400,{'error':str(e)})
            return self.reply(200,{'story_id':cid,'name':body['name'].strip()})
        if path == '/api/stories/pinned/restore':
            try:
                n=min(int(self.headers.get('Content-Length',0) or 0),1024)
                body=json.loads(self.rfile.read(n) or b'{}') if n else {}
                if not isinstance(body,dict): raise ValueError('body must be an object')
                return self.reply(202,restore_pinned(body.get('story_id')))
            except PermissionError as e: return self.reply(403,{'error':str(e)})
            except (ValueError, json.JSONDecodeError) as e: return self.reply(409,{'error':str(e)})
            except OSError as e: return self.reply(503,{'error':f'proxy unavailable: {e}'})
        for action in ('pin','unpin','hide','unhide'):
            if path.startswith('/api/stories/') and path.endswith('/'+action):
                cid=path[len('/api/stories/'):-len(action)-1]
                try: getattr(STATE,f'{action}_story')(cid, extra_files=story_file_ids())
                except ValueError as e:
                    return self.reply(404 if str(e)=='unknown story' else 400,{'error':str(e)})
                STATE.log_event('map', f'{action} map {cid}', source='ha')
                return self.reply(200,next((s for s in list_stories(True) if s['story_id']==cid),{'story_id':cid}))
        if path.startswith('/api/stories/') and path.endswith('/restore'):
            if not ENABLE_RESTORE:
                return self.reply(403,{'error':'map restore disabled (set S8_ENABLE_MAP_RESTORE=true)'})
            cid=path[len('/api/stories/'):-len('/restore')]
            try: return self.reply(202,restore_story(cid))
            except ValueError as e: return self.reply(409,{'error':str(e)})
            except OSError as e: return self.reply(503,{'error':f'proxy unavailable: {e}'})
        if path == '/api/proxy/area_setting':
            # The proxy reports 360's getAreaSetting answer (app edits) so our copy stays in sync.
            try:
                cid=parse_qs(urlsplit(self.path).query).get('cleanId',[''])[0]
                n=min(int(self.headers.get('Content-Length',0) or 0),1<<20)
                return self.reply(200,record_cloud_area_setting(cid,self.rfile.read(n)))
            except (ValueError,TypeError,KeyError) as e: return self.reply(400,{'error':str(e)})
        if path.startswith('/api/materials/') and path.endswith('/reset'):
            name=path.split('/')[3]
            try: STATE.reset_material(name)
            except ValueError as e: return self.reply(400,{'error':str(e)})
            return self.reply(200,{'material':name,'local_only':True,'value':STATE.materials().get(name)})
        return self.reply(405,{'error':'robot commands not enabled'})

    def log_message(self,fmt,*args): log.info('%s %s',self.client_address[0],fmt % args)


def main():
    bind=os.environ.get('S8_BIND','127.0.0.1')
    if bind not in ('127.0.0.1','::1') and not TOKEN:
        raise SystemExit('S8_TOKEN_FILE required for non-loopback binding')
    threading.Thread(target=socket_reader,daemon=True).start()
    threading.Thread(target=status_poller,daemon=True).start()
    threading.Thread(target=path_poller,daemon=True).start()
    server=ThreadingHTTPServer((bind,int(os.environ.get('S8_PORT','8787'))),API)
    log.info('HTTP listening on %s:%s',bind,server.server_address[1])
    server.serve_forever()

if __name__=='__main__': main()
