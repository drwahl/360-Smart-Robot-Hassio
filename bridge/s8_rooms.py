"""Per-room settings ("area settings") for the S8, served locally instead of by 360's cloud.

Captured from the 360 app on the S8:
  * Room names and per-room settings live in 360's cloud. After an edit in the app the cloud
    pushes 26100 {"cleanid": <cleanId>, "cmd": "areaModify", "mapId": 9, "mapUrl": ""};
    the robot answers {"code": 0}, then fetches
      POST https://q.smart.360.cn/clean/record/getAreaSetting   devType=3&sn=<serial>&cleanId=<cleanId>
    and gets {"errno": 0, "errmsg": "success", "data": {"areaSetting": "<JSON string>"}}.
    Seconds later its next 20002 map push shows the change in smartArea.
  * Room clean from the app: the app saves activeIds (rooms to clean) in the cloud, the cloud
    pushes 26100 {"cleanid": ..., "cmd": "start", "mapId": 0, "mapUrl": ""}, the robot fetches
    getAreaSetting (activeIds = the selected rooms) and starts.

areaSetting (keys sorted, as captured):
  {"activeIds": [ids], "areaCleanActiveId": [], "autoOrder": true, "cleanTimes": 1, "isAttrOn": 1,
   "mapId": 9, "value": [room, ...]}
  room: {["active": "normal",] "cleanTimes": 1|2, "id": n, "material": 0, "name": base64(utf-8),
         "radius": 0, "relativeRoom": -1, "roomType": ""|"kitchen"|"hallway"|..., "vertexs": [[x,y]...] (mm),
         "waterPump": 0-3, "windMode": "auto"|...}

This module is pure: it builds/validates that JSON from the robot's map (geometry, ids), the last
copy seen from 360's cloud (for fields we don't manage) and the bridge's overrides.
"""
import base64
import copy
import json
import time

# Only "auto" has been seen from the S8; the other names follow the app's suction labels (unverified).
WIND_MODES = ('quiet', 'auto', 'strong', 'max')
SUCTION_ALIASES = {'standard': 'auto'}
WATER_RANGE = (0, 3)
PASSES_RANGE = (1, 2)
MAX_NAME = 24
MAX_ROOM_ID = 63

ROOM_DEFAULTS = {'cleanTimes': 1, 'material': 0, 'radius': 0, 'relativeRoom': -1,  # roomType: only if known
                 'waterPump': 1, 'windMode': 'auto'}
# Per-room keys taken from the map push / cloud copy (geometry comes only from the map).
ROOM_KEYS = ('active', 'cleanTimes', 'material', 'name', 'radius', 'relativeRoom', 'roomType',
             'waterPump', 'windMode')
TOP_DEFAULTS = {'activeIds': [], 'areaCleanActiveId': [], 'autoOrder': True, 'cleanTimes': 1, 'isAttrOn': 1}
# An HA room-clean selection (activeIds) only applies to the fetch that follows our own 26100 start;
# afterwards the cloud's selection (the app's) applies again, so app room cleans keep working.
SELECTION_TTL = 300


def encode_name(name):
    return base64.b64encode(name.encode('utf-8')).decode()


def decode_name(b64):
    try: return base64.b64decode(b64).decode('utf-8', errors='replace')
    except (ValueError, TypeError): return str(b64)


def check_name(name):
    name = str(name or '').strip()
    if not 1 <= len(name) <= MAX_NAME or any(ord(c) < 32 for c in name):
        raise ValueError(f'room name must be 1-{MAX_NAME} printable characters')
    return name


def check_suction(v):
    v = SUCTION_ALIASES.get(v, v)
    if v not in WIND_MODES: raise ValueError(f'suction must be one of {list(WIND_MODES)}')
    return v


def _check_int(v, lo, hi, what):
    if type(v) is not int or not lo <= v <= hi: raise ValueError(f'{what} must be {lo}-{hi}')
    return v


def _selection(ov, now=None):
    """activeIds override if still pending, else None."""
    if not ov or 'activeIds' not in ov: return None
    if (now if now is not None else time.time()) > ov.get('activeUntil', 0): return None
    return ov['activeIds']


def has_override(ov, now=None):
    """True when the bridge (not 360) should answer getAreaSetting for this map."""
    return bool(ov) and (bool(ov.get('rooms')) or _selection(ov, now) is not None)


def build(map_data=None, cloud=None, overrides=None, now=None):
    """areaSetting for one saved map. Layers, lowest first: defaults < map push < cloud copy <
    bridge overrides. Room set and outlines come from the map push when we have one."""
    cloud = cloud or {}; ov = overrides or {}
    cloud_rooms = {int(r['id']): r for r in cloud.get('value') or [] if isinstance(r, dict) and 'id' in r}
    map_rooms = ((map_data or {}).get('smartArea') or {}).get('value') or []
    src = map_rooms or list(cloud_rooms.values())
    if not src: raise ValueError('no rooms known for this map yet')
    room_ov = {int(k): v for k, v in (ov.get('rooms') or {}).items()}
    value = []
    for mr in src:
        rid = int(mr['id'])
        e = dict(ROOM_DEFAULTS)
        for layer in (mr, cloud_rooms.get(rid) or {}):
            e.update({k: copy.deepcopy(layer[k]) for k in ROOM_KEYS if k in layer})
        e['id'] = rid
        e['vertexs'] = [[int(p[0]), int(p[1])] for p in mr.get('vertexs') or []]
        o = room_ov.get(rid) or {}
        if 'name' in o: e['name'] = encode_name(o['name'])
        for k in ('windMode', 'waterPump', 'cleanTimes'):
            if k in o: e[k] = o[k]
        e.setdefault('name', encode_name(f'Room {rid}'))
        value.append(e)
    ids = [r['id'] for r in value]
    top = dict(TOP_DEFAULTS)
    top.update({k: copy.deepcopy(cloud[k]) for k in TOP_DEFAULTS if k in cloud})
    top['mapId'] = (map_data or {}).get('mapId', cloud.get('mapId'))
    sel = _selection(ov, now)
    active = sel if sel is not None else top['activeIds']
    top['activeIds'] = [i for i in active if i in ids]
    top['areaCleanActiveId'] = [i for i in top['areaCleanActiveId'] if i in ids]
    top['value'] = value
    validate(top)
    return top


def validate(s):
    """Reject anything the robot should never be handed."""
    if not isinstance(s, dict): raise ValueError('areaSetting must be an object')
    for k in ('activeIds', 'areaCleanActiveId', 'value'):
        if not isinstance(s.get(k), list): raise ValueError(f'areaSetting.{k} must be a list')
    if type(s.get('mapId')) is not int: raise ValueError('areaSetting.mapId must be an integer')
    ids = set()
    for r in s['value']:
        if not isinstance(r, dict): raise ValueError('room must be an object')
        rid = _check_int(r.get('id'), 0, MAX_ROOM_ID, 'room id')
        if rid in ids: raise ValueError(f'duplicate room id {rid}')
        ids.add(rid)
        if r.get('windMode') not in WIND_MODES: raise ValueError(f'room {rid}: bad windMode {r.get("windMode")!r}')
        _check_int(r.get('waterPump'), *WATER_RANGE, f'room {rid} waterPump')
        _check_int(r.get('cleanTimes'), *PASSES_RANGE, f'room {rid} cleanTimes')
        try: base64.b64decode(r.get('name') or '', validate=True)
        except (ValueError, TypeError): raise ValueError(f'room {rid}: name is not base64') from None
        v = r.get('vertexs')
        if not isinstance(v, list) or len(v) < 3 or not all(
                isinstance(p, list) and len(p) == 2 and all(type(c) is int for c in p) for p in v):
            raise ValueError(f'room {rid}: vertexs must be >= 3 [x, y] points')
    for k in ('activeIds', 'areaCleanActiveId'):
        if not set(s[k]) <= ids: raise ValueError(f'areaSetting.{k} names unknown rooms')
    return s


def describe(s):
    """Friendly per-room view for HA."""
    active = set(s.get('activeIds') or [])
    return [{'id': r['id'], 'name': decode_name(r.get('name')), 'suction': r.get('windMode'),
             'water': r.get('waterPump'), 'passes': r.get('cleanTimes'), 'room_type': r.get('roomType') or None,
             'selected': r['id'] in active} for r in s['value']]


def apply_change(overrides, setting, room_id, name=None, suction=None, water=None, passes=None):
    """New overrides dict with one room's changes. setting = current effective areaSetting."""
    if not any(r['id'] == room_id for r in setting['value']): raise ValueError(f'no room {room_id}')
    ch = {}
    if name is not None: ch['name'] = check_name(name)
    if suction is not None: ch['windMode'] = check_suction(suction)
    if water is not None: ch['waterPump'] = _check_int(water, *WATER_RANGE, 'water')
    if passes is not None: ch['cleanTimes'] = _check_int(passes, *PASSES_RANGE, 'passes')
    if not ch: raise ValueError('nothing to change (give name, suction, water or passes)')
    ov = copy.deepcopy(overrides or {})
    ov.setdefault('rooms', {}).setdefault(str(room_id), {}).update(ch)
    return ov


def select_rooms(overrides, setting, rooms, now=None):
    """New overrides with activeIds = rooms for the next room clean (expires after SELECTION_TTL)."""
    if not isinstance(rooms, list) or not rooms: raise ValueError('rooms must be a non-empty list of room ids')
    ids = {r['id'] for r in setting['value']}
    out = []
    for i in rooms:
        if type(i) is not int or i not in ids: raise ValueError(f'no room {i!r}')
        if i not in out: out.append(i)
    ov = copy.deepcopy(overrides or {})
    ov['activeIds'] = out
    ov['activeUntil'] = (now if now is not None else time.time()) + SELECTION_TTL
    return ov


def reconcile(overrides, old_cloud, new_cloud):
    """App edits win per field: drop bridge overrides for every room field that changed in 360's
    copy since we last saw it (the app user changed it after us). Pending selection is dropped too
    whenever the app saved a selection of its own. Returns (overrides, dropped list)."""
    ov = copy.deepcopy(overrides or {})
    if not old_cloud or not ov: return ov, []
    old = {r.get('id'): r for r in old_cloud.get('value') or []}
    new = {r.get('id'): r for r in new_cloud.get('value') or []}
    dropped = []
    for rid, o in list((ov.get('rooms') or {}).items()):
        a, b = old.get(int(rid)) or {}, new.get(int(rid)) or {}
        for f in list(o):
            if a.get(f) != b.get(f):
                del o[f]; dropped.append(f'room {rid} {f}')
        if not o: del ov['rooms'][rid]
    if 'rooms' in ov and not ov['rooms']: del ov['rooms']
    if 'activeIds' in ov and old_cloud.get('activeIds') != new_cloud.get('activeIds'):
        ov.pop('activeIds'); ov.pop('activeUntil', None); dropped.append('activeIds')
    return ov, dropped


def envelope(setting):
    """Exactly the cloud's HTTP response body for getAreaSetting."""
    return {'errno': 0, 'errmsg': 'success',
            'data': {'areaSetting': json.dumps(setting, sort_keys=True, separators=(',', ':'))}}


def parse_envelope(resp):
    """areaSetting dict from a cloud getAreaSetting response (dict or JSON text)."""
    if isinstance(resp, (bytes, str)): resp = json.loads(resp)
    if not isinstance(resp, dict) or resp.get('errno') != 0:
        raise ValueError('cloud getAreaSetting response is not a success')
    inner = (resp.get('data') or {}).get('areaSetting')
    s = json.loads(inner) if isinstance(inner, str) else inner
    return validate(s)


def modify_command(clean_id, map_id):
    """26100 the cloud sends after a room edit."""
    return {'cleanid': clean_id, 'cmd': 'areaModify', 'mapId': map_id, 'mapUrl': ''}


def start_command(clean_id):
    """26100 the cloud sends for an app room clean (rooms come from activeIds)."""
    return {'cleanid': clean_id, 'cmd': 'start', 'mapId': 0, 'mapUrl': ''}


def ack_ok(reply):
    """Robot acknowledges 26100 with {"code": 0}."""
    return not isinstance(reply, dict) or reply.get('code') in (None, 0)
