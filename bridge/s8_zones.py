"""S8 no-go zones / mop-only zones / virtual walls. Confirmed on the S8 by capturing the app.

The app writes the WHOLE zone list in one composite command (30000):
  {"cmds": [{"infoType": "21003", "data": {"autoOrder": false, "cleanTimes": 0, "isAttrOn": 0,
                                            "mapId": <mapId>, "value": [zone, ...]}},
            {"infoType": "21023", "data": {"cleanId": [-1, <zone ids>...], "extraAreas": [],
                                            "mapId": <mapId>}}],
   "mainCmds": ["21005"]}
and the robot answers {"cmds":[{21003 ok},{21023 ok}], "fastCmds":[21003, 21023]} without
starting a clean.

Zone entry (app-created shape):
  {"active": "forbid"|"line", "forbidType": "all"|"mop", "id": n, "name": "rectN",
   "vertexs": [[x,y]...] (mm; 4 corners for a box, 2 points for a wall),
   "cleanTimes": 0, "material": 0, "radius": 0, "relativeRoom": -1, "waterPump": 0}
The map push (20002 `area`) reports walls padded to 4 points with [0,0]; strip that on write.
"""
import copy

KINDS = {'no_go': ('forbid', 'all'), 'no_mop': ('forbid', 'mop'), 'wall': ('line', 'all')}
MAX_ZONES = 32
COORD_LIMIT = 100_000  # mm; the S8 map spans about +/-12 m


def kind_of(z):
    if z.get('active') == 'line': return 'wall'
    return 'no_mop' if z.get('forbidType') == 'mop' else 'no_go'


def _points(z):
    return [list(p) for p in z.get('vertexs') or [] if list(p) != [0, 0]]


def describe(z):
    return {'id': z['id'], 'type': kind_of(z), 'name': z.get('name'), 'points': _points(z)}


def from_map(area):
    """Normalise zones from a 20002 map push into the write shape."""
    out = []
    for z in area or []:
        e = {'active': z.get('active'), 'cleanTimes': 0, 'forbidType': z.get('forbidType', 'all'),
             'id': int(z['id']), 'material': 0, 'name': z.get('name') or f"rect{z['id']}",
             'radius': 0, 'relativeRoom': -1, 'vertexs': _points(z), 'waterPump': 0}
        if 'mode' in z: e['mode'] = z['mode']
        if 'tag' in z: e['tag'] = z['tag']
        out.append(e)
    return out


def _check_point(p):
    if (not isinstance(p, (list, tuple)) or len(p) != 2
            or not all(isinstance(v, (int, float)) and abs(v) <= COORD_LIMIT for v in p)):
        raise ValueError('points must be [x, y] in millimetres')
    return [int(round(p[0])), int(round(p[1]))]


def make(kind, points=None, rect=None):
    """Build a zone entry. rect = [x1, y1, x2, y2] (mm) for boxes; points for walls/polygons."""
    if kind not in KINDS: raise ValueError(f'type must be one of {list(KINDS)}')
    active, forbid = KINDS[kind]
    if rect is not None:
        if kind == 'wall': raise ValueError('a wall takes two points, not a rectangle')
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            raise ValueError('rect must be [x1, y1, x2, y2] in millimetres')
        (x1, y1), (x2, y2) = _check_point(rect[:2]), _check_point(rect[2:])
        if x1 == x2 or y1 == y2: raise ValueError('rectangle has zero area')
        lo_x, hi_x, lo_y, hi_y = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
        pts = [[lo_x, lo_y], [hi_x, lo_y], [hi_x, hi_y], [lo_x, hi_y]]
    else:
        pts = [_check_point(p) for p in points or []]
    if kind == 'wall' and len(pts) != 2: raise ValueError('a wall needs exactly two points')
    if kind != 'wall' and len(pts) != 4: raise ValueError('a zone needs four corner points (or rect)')
    return {'active': active, 'cleanTimes': 0, 'forbidType': forbid, 'id': None, 'material': 0,
            'name': None, 'radius': 0, 'relativeRoom': -1, 'vertexs': pts, 'waterPump': 0}


def apply(zones, op, zone_id=None, kind=None, points=None, rect=None):
    """Return the new zone list. ops: add, delete, clear."""
    zones = copy.deepcopy(zones)
    if op == 'add':
        if len(zones) >= MAX_ZONES: raise ValueError(f'at most {MAX_ZONES} zones')
        z = make(kind, points, rect)
        z['id'] = max([e['id'] for e in zones], default=-1) + 1
        z['name'] = f"rect{z['id']}"
        zones.append(z)
    elif op == 'delete':
        if not any(e['id'] == zone_id for e in zones): raise ValueError(f'no zone {zone_id}')
        zones = [e for e in zones if e['id'] != zone_id]
    elif op == 'clear':
        zones = []
    else:
        raise ValueError('unknown zone operation')
    return zones


def write_command(map_id, zones):
    """The exact composite command the app sends."""
    return {'cmds': [
        {'data': {'autoOrder': False, 'cleanTimes': 0, 'isAttrOn': 0, 'mapId': map_id, 'value': zones},
         'infoType': '21003'},
        {'data': {'cleanId': [-1] + [z['id'] for z in zones], 'extraAreas': [], 'mapId': map_id},
         'infoType': '21023'}],
        'mainCmds': ['21005']}


def write_ok(reply):
    """Robot reply to the composite: both sub-commands must be ok."""
    sub = {str(c.get('infoType')): c.get('message') for c in (reply or {}).get('cmds') or []}
    return sub.get('21003') == 'ok' and sub.get('21023') == 'ok'


# ---- zone (area) cleaning: clean only inside drawn boxes ----------------------
# Captured from the app on the S8:
#   30000 {"cmds": [{"infoType": "21023", "data": {"cleanId": [-2], "mapId": 9, "extraAreas": [
#            {"active": "normal", "cacheType": "cacheTypeAdd", "cleanTimes": 0, "id": 3,
#             "material": 0, "name": "rect3", "radius": 0, "relativeRoom": -1,
#             "vertexs": [[-3482,-240],[-5482,-240],[-5482,1759],[-3482,1759]], "waterPump": 0}]}},
#          {"infoType": "21005", "data": {"mode": "reAppointClean"}}],
#   "mainCmds": ["21005"]}
# Robot: both ok, status -> mode "sweep", subMode "area". cleanId [-2] = "no rooms".
MAX_CLEAN_AREAS = 5


def clean_areas_command(map_id, rects, first_id=0):
    """rects: list of [x1, y1, x2, y2] (mm). Ids follow the app (it used the next free id)."""
    if not rects or len(rects) > MAX_CLEAN_AREAS:
        raise ValueError(f'give 1-{MAX_CLEAN_AREAS} areas')
    areas = []
    for i, r in enumerate(rects):
        z = make('no_go', rect=r)  # reuse validation / corner ordering
        zid = first_id + i
        areas.append({'active': 'normal', 'cacheType': 'cacheTypeAdd', 'cleanTimes': 0, 'id': zid,
                      'material': 0, 'name': f'rect{zid}', 'radius': 0, 'relativeRoom': -1,
                      'vertexs': z['vertexs'], 'waterPump': 0})
    return {'cmds': [
        {'data': {'cleanId': [-2], 'extraAreas': areas, 'mapId': map_id}, 'infoType': '21023'},
        {'data': {'mode': 'reAppointClean'}, 'infoType': '21005'}],
        'mainCmds': ['21005']}


def clean_ok(reply):
    sub = {str(c.get('infoType')): c.get('message') for c in (reply or {}).get('cmds') or []}
    return sub.get('21023') == 'ok' and sub.get('21005') == 'ok'
