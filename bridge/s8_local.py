"""Offline S8 state store and map renderer. No robot commands or cloud credentials.

Map/zone coordinates are millimetres; grid is raw LZ4 block in row-major order.
The local reset baseline changes only *displayed* consumable lifetime; it does not
reset the robot/cloud counter. Back up state.sqlite3 to retain maps and history.
"""
import base64
import hashlib
import io
import json
import sqlite3
import time
from pathlib import Path
from PIL import Image, ImageDraw

SCHEMA = """
CREATE TABLE IF NOT EXISTS maps (
 map_id INTEGER PRIMARY KEY, observed_at INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS map_revisions (
 revision_id INTEGER PRIMARY KEY, map_id INTEGER NOT NULL, observed_at INTEGER NOT NULL,
 digest TEXT NOT NULL, data TEXT NOT NULL, UNIQUE(map_id,digest)
);
CREATE TABLE IF NOT EXISTS sessions (
 id INTEGER PRIMARY KEY, started_at INTEGER NOT NULL, ended_at INTEGER,
 clean_id TEXT, mode TEXT, area REAL, duration REAL, map_id INTEGER
);
CREATE TABLE IF NOT EXISTS consumables (
 name TEXT PRIMARY KEY, baseline REAL NOT NULL, reset_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, data TEXT NOT NULL);
-- Multi-story maps. The robot reports the same mapId for every story; the
-- cleanId ("<sn>-<unix time map was created>") is the real identity.
CREATE TABLE IF NOT EXISTS stories (
 clean_id TEXT PRIMARY KEY, name TEXT, created_at INTEGER, observed_at INTEGER NOT NULL,
 map_id INTEGER, data TEXT NOT NULL
);
-- Opaque gzip blob the robot downloads for changeMap (21025). Only file we can
-- hand back to the robot to restore a story; md5 must match exactly.
CREATE TABLE IF NOT EXISTS story_files (
 clean_id TEXT PRIMARY KEY, md5 TEXT NOT NULL, size INTEGER NOT NULL,
 captured_at INTEGER NOT NULL, blob BLOB NOT NULL
);
-- Problems the robot reported (errorState / 20003 notices / inferred). One row per
-- occurrence; cleared_at is set when the robot stops reporting it.
CREATE TABLE IF NOT EXISTS alerts (
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, code INTEGER NOT NULL,
 category TEXT NOT NULL, message TEXT NOT NULL, raw TEXT,
 raised_at INTEGER NOT NULL, cleared_at INTEGER
);
-- Zone list as it was before each bridge-initiated zone write (undo).
CREATE TABLE IF NOT EXISTS zone_snapshots (
 id INTEGER PRIMARY KEY, story_id TEXT, map_id INTEGER, taken_at INTEGER NOT NULL,
 reason TEXT, zones TEXT NOT NULL
);
-- Friendly zone names (the robot only stores rectN). Keyed by story + zone geometry so a
-- label follows its zone even if ids are renumbered.
CREATE TABLE IF NOT EXISTS zone_labels (
 story_id TEXT NOT NULL, geom TEXT NOT NULL, label TEXT NOT NULL, PRIMARY KEY(story_id, geom)
);
-- Durable troubleshooting log: mode/map changes, robot notices and errors, commands (who sent
-- them: ha = this bridge, cloud = 360 app/cloud). Pruned to EVENT_RETENTION_DAYS.
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, source TEXT,
 summary TEXT NOT NULL, detail TEXT
);
CREATE INDEX IF NOT EXISTS events_at ON events(at);
-- Cleaning path of finished runs (21011), downsampled. One row per robot pathID.
CREATE TABLE IF NOT EXISTS path_runs (
 path_id INTEGER PRIMARY KEY, story_id TEXT, started_at REAL, ended_at REAL NOT NULL,
 total INTEGER NOT NULL, points TEXT NOT NULL
);
-- User decisions about saved maps (kept apart from `stories` so maps we only have a captured
-- file for can be pinned/hidden too). pinned_at: the user's "home" map for a floor.
-- hidden: NULL = automatic, 1 = hidden by the user, 0 = shown by the user (overrides auto-hide),
-- 2 = forgotten (DELETE: bridge metadata removed; captured files are never deleted).
-- last_active_at: when the robot last stopped using this map (picks the right pinned map).
CREATE TABLE IF NOT EXISTS story_meta (
 clean_id TEXT PRIMARY KEY, pinned_at INTEGER, hidden INTEGER, hidden_at INTEGER, last_active_at INTEGER
);
"""
ACTIVE = {'clean', 'sweep', 'mop', 'edgeClean', 'spotClean', 'zoneClean', 'areaClean',
          'totalClean', 'appointClean', 'pointClean'}  # S8 reports 'sweep' while cleaning
# Columns added after the first release; applied on startup to existing databases.
MIGRATIONS = ["ALTER TABLE sessions ADD COLUMN end_mode TEXT",
              "ALTER TABLE map_revisions ADD COLUMN clean_id TEXT"]

# Per-story revision retention: the newest REVISIONS_KEEP_LAST, plus the newest of each day for
# REVISIONS_DAILY_DAYS days, plus the very first revision (the map as originally learned).
REVISIONS_KEEP_LAST = 20
REVISIONS_DAILY_DAYS = 30
# A map that is not pinned, named, restorable or active is hidden by default. If it lived less
# than this (created -> last push) it was a throwaway (robot started somewhere it couldn't
# localise and built a new map), reported as hidden_reason 'abandoned'.
ABANDONED_SECONDS = 24 * 3600


def _zone_points(z):
    return [list(p) for p in z.get('vertexs') or [] if list(p) != [0, 0]]


def revision_key(data: dict) -> dict:
    """What makes two 20002 pushes different revisions of a map: the grid, its frame, the dock,
    and room/zone *geometry and identity*. Everything else in a room/zone entry (per-run
    counters, settings echoes, ordering) and the per-run fields of the push (path, cleanId of the
    run, timestamps) is ignored so the same map pushed after every run is not a new revision."""
    rooms = sorted(({'id': r.get('id'), 'name': r.get('name'), 'vertexs': r.get('vertexs')}
                    for r in (data.get('smartArea') or {}).get('value', []) or []),
                   key=lambda r: (str(r['id']), json.dumps(r['vertexs'])))
    zones = sorted(({'id': z.get('id'), 'active': z.get('active'), 'forbidType': z.get('forbidType', 'all'),
                     'vertexs': _zone_points(z)} for z in data.get('area') or []),
                   key=lambda z: (str(z['id']), json.dumps(z['vertexs'])))
    key = {k: data.get(k) for k in ('width', 'height', 'resolution', 'x_min', 'y_min', 'map', 'chargeHandlePos')}
    key.update(story=data.get('cleanId') or '', rooms=rooms, zones=zones)
    return key


def revisions_to_keep(rows, now, keep_last=REVISIONS_KEEP_LAST, daily_days=REVISIONS_DAILY_DAYS):
    """rows: [(revision_id, observed_at)] newest first. Returns the set of ids to keep."""
    keep = {rid for rid, _ in rows[:keep_last]}
    if rows: keep.add(rows[-1][0])  # first revision ever seen
    days = set()
    for rid, at in rows:
        if at < now - daily_days * 86400: continue
        day = time.strftime('%Y-%m-%d', time.localtime(at))
        if day not in days: days.add(day); keep.add(rid)  # newest of that day
    return keep


def decode_block(src: bytes, expected: int) -> bytes:
    """Decode raw LZ4 block with explicit size and offset checks (no lz4 dependency)."""
    dst = bytearray(); i = 0
    while i < len(src):
        token = src[i]; i += 1
        literal = token >> 4
        if literal == 15:
            while True:
                if i >= len(src): raise ValueError('truncated LZ4 literal length')
                b = src[i]; i += 1; literal += b
                if b != 255: break
        if i + literal > len(src) or len(dst) + literal > expected:
            raise ValueError('LZ4 literal overflow')
        dst.extend(src[i:i+literal]); i += literal
        if i == len(src): break
        if i + 2 > len(src): raise ValueError('truncated LZ4 offset')
        offset = src[i] | src[i+1] << 8; i += 2
        if offset == 0 or offset > len(dst): raise ValueError('invalid LZ4 offset')
        count = (token & 15) + 4
        if token & 15 == 15:
            while True:
                if i >= len(src): raise ValueError('truncated LZ4 match length')
                b = src[i]; i += 1; count += b
                if b != 255: break
        if len(dst) + count > expected: raise ValueError('LZ4 match overflow')
        for _ in range(count): dst.append(dst[-offset])
    if len(dst) != expected: raise ValueError('LZ4 decoded length mismatch')
    return bytes(dst)


def unpack_grid(data: dict) -> bytes:
    encoded = data['map'].replace(' ', '+')  # captured form-urlencoded '+' may be decoded as space
    src = base64.b64decode(encoded, validate=True)
    if len(src) != data['lz4_len']: raise ValueError('LZ4 encoded length mismatch')
    w, h = int(data['width']), int(data['height'])
    if not 0 < w*h <= 4_000_000: raise ValueError('invalid map dimensions')
    return decode_block(src, w*h)


def valid_clean_id(clean_id) -> bool:
    """cleanId is '<serial>-<unix seconds>'; reject anything that could escape a URL/path."""
    if not isinstance(clean_id, str) or len(clean_id) > 64 or '-' not in clean_id: return False
    serial, _, stamp = clean_id.rpartition('-')
    return serial.isalnum() and stamp.isdigit()


def created_from_clean_id(clean_id):
    try: return int(clean_id.rpartition('-')[2])
    except (AttributeError, ValueError): return None


def default_story_name(created):
    return 'Map ' + time.strftime('%Y-%m-%d', time.localtime(created)) if created else 'Map'


# Error/notice code table. Populated from evidence (see bridge/error_codes.json);
# unknown codes still surface as alerts, just with a generic message.
LOST_CODE = -1
_CODE_TABLE = {('inferred', LOST_CODE): ('lost', 'Robot lost its map / position (no map loaded)')}


def load_code_table(path):
    """Merge a JSON table [{"source","code","category","meaning"}...] into the lookup."""
    try: rows = json.loads(Path(path).read_text())
    except (OSError, ValueError): return 0
    n = 0
    for r in rows if isinstance(rows, list) else []:
        try: _CODE_TABLE[(r['source'], int(r['code']))] = (r.get('category') or 'other', r['meaning']); n += 1
        except (KeyError, TypeError, ValueError): continue
    return n


def describe_code(source, code):
    if (source, code) in _CODE_TABLE: return _CODE_TABLE[(source, code)]
    label = {'errorState': 'Robot error', 'notice': 'Robot notice'}.get(source, 'Robot alert')
    return 'other', f'{label} {code} (unknown code)'


def map_metadata(data: dict) -> dict:
    rooms = []
    for room in data.get('smartArea', {}).get('value', []):
        item = {k: v for k, v in room.items() if k not in ('vertexs', 'name')}
        item['name'] = base64.b64decode(room['name']).decode('utf-8', errors='replace')
        item['vertexs'] = room['vertexs']
        rooms.append(item)
    return {'map_id': data['mapId'], 'width': data['width'], 'height': data['height'],
            'resolution': data['resolution'], 'rooms': rooms,
            'zones': data.get('area', []), 'dock': data.get('chargeHandlePos')}


def map_frame(data: dict) -> dict:
    """Geometry the map card needs to place things on the floor image (app orientation).

    Image pixel (px, py) at scale s, for a point (x, y) in mm:
        px = (width - (x/1000 - x_min)/resolution) * s
        py = ((y/1000 - y_min)/resolution) * s
    """
    return {'width': int(data['width']), 'height': int(data['height']),
            'resolution': data['resolution'], 'x_min': data['x_min'], 'y_min': data['y_min'],
            'mirror_x': True}


def render_map(data: dict, scale: int = 3, overlays: bool = True, dock_mm=None) -> bytes:
    """Render in the Android app's orientation (confirmed on the S8): grid rows in
    stored order, x mirrored. Overlays use the same transform; labels drawn upright.
    overlays=False gives the bare floor plan for the interactive card.
    dock_mm: [x, y] in mm (from Store.dock()); chargeHandlePos is not usable as-is."""
    w, h = int(data['width']), int(data['height'])
    grid = unpack_grid(data)
    palette = {0: (45,45,45), 127: (215,215,215), 255: (255,255,255)}
    im = Image.new('RGB', (w, h))
    im.putdata([palette.get(v, (255,0,255)) for v in grid])
    im = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT).resize((w*scale, h*scale), Image.Resampling.NEAREST)
    draw = ImageDraw.Draw(im, 'RGBA')
    if not overlays:
        out = io.BytesIO(); im.save(out, format='PNG'); return out.getvalue()
    x0, y0, res = data['x_min'], data['y_min'], data['resolution']
    def px(pair):
        x, y = pair
        return ((w - (x/1000 - x0)/res) * scale, ((y/1000 - y0)/res) * scale)
    colors = [(230,25,75),(60,180,75),(255,225,25),(0,130,200),
              (245,130,48),(145,30,180),(70,240,240),(240,50,230),
              (210,245,60),(250,190,212),(0,128,128),(170,110,40)]
    for room in data.get('smartArea', {}).get('value', []):
        points = [px(p) for p in room['vertexs']]
        if len(points) < 3: continue
        color = colors[int(room['id']) % len(colors)]
        draw.polygon(points, fill=color+(60,), outline=color+(255,))
        cx = sum(p[0] for p in points)/len(points); cy = sum(p[1] for p in points)/len(points)
        name = base64.b64decode(room['name']).decode('utf-8', errors='replace')
        draw.text((cx,cy), name, fill=(0,0,0,255))
    for zone in data.get('area', []):
        points = [px(p) for p in zone['vertexs'] if p != [0,0]]
        if len(points) < 2: continue
        color = (0,75,240,255) if zone.get('forbidType') == 'mop' else (240,0,0,255)
        if zone['active'] == 'line' or len(points) == 2:
            draw.line(points, fill=color, width=4)
        elif len(points) >= 3:
            draw.polygon(points, fill=color[:3]+(65,), outline=color)
    if dock_mm:
        x, y = px(dock_mm)
        draw.ellipse((x-7,y-7,x+7,y+7), fill=(0,190,0,255), outline=(255,255,255,255), width=2)
    out = io.BytesIO(); im.save(out, format='PNG'); return out.getvalue()


class Store:
    def __init__(self, path):
        path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        for stmt in MIGRATIONS:
            try: self.db.execute(stmt)
            except sqlite3.OperationalError: pass  # already applied
        try:  # revisions stored before clean_id existed: attribute them to their story
            self.db.execute("UPDATE map_revisions SET clean_id=json_extract(data,'$.cleanId') "
                            "WHERE clean_id IS NULL AND json_extract(data,'$.cleanId') != ''")
        except sqlite3.OperationalError: pass  # sqlite without JSON1: legacy rows stay unattributed
        self.db.commit()
        self.current = {}

    def put_map(self, data, now=None):
        unpack_grid(data)  # reject corrupt snapshots
        now = int(now or time.time()); payload = json.dumps(data)
        # Geometry, rooms and zones of one story determine a revision (see revision_key).
        digest = hashlib.sha256(json.dumps(revision_key(data),sort_keys=True,separators=(',',':')).encode()).hexdigest()
        cur = self.db.execute('INSERT OR IGNORE INTO map_revisions(map_id,observed_at,digest,data,clean_id) VALUES (?,?,?,?,?)',
                              (data['mapId'],now,digest,payload,data.get('cleanId') or None))
        if cur.rowcount: self.prune_revisions(data['mapId'], data.get('cleanId') or None, now)
        self.db.execute('INSERT INTO maps VALUES (?,?,?) ON CONFLICT(map_id) DO UPDATE SET observed_at=excluded.observed_at,data=excluded.data',
                        (data['mapId'], now, payload))
        cid = data.get('cleanId')
        if cid:
            self.db.execute('INSERT INTO stories(clean_id,created_at,observed_at,map_id,data) VALUES (?,?,?,?,?) '
                            'ON CONFLICT(clean_id) DO UPDATE SET observed_at=excluded.observed_at,map_id=excluded.map_id,data=excluded.data',
                            (cid, created_from_clean_id(cid), now, data['mapId'], payload))
        self.db.commit()

    # ---- dock position --------------------------------------------------------
    # The robot's chargeHandlePos is NOT in map-grid cells (verified on the S8: read as cells it
    # lands ~4 m from where the robot actually docks). The reliable source is the robot's own
    # status `pos` (mm) while it reports charge/fullcharge, so remember that per map.
    def note_dock(self, status):
        if status.get('mode') not in ('charge', 'fullcharge'): return
        pos, cid = status.get('pos'), status.get('cleanId')
        if not cid or not isinstance(pos, list) or len(pos) != 2: return
        key = f'dock:{cid}'
        new = {'pos': [int(pos[0]), int(pos[1])], 'phi': status.get('phi'), 'seen_at': int(time.time())}
        if self.get_state(key).get('pos') != new['pos']: self.set_state(key, new)

    def dock(self, clean_id):
        return self.get_state(f'dock:{clean_id}') or None

    # ---- multi-story maps -------------------------------------------------
    def stories(self, extra_files=None, now=None):
        """Every known saved map, classified. extra_files: {cleanId: md5} of map files captured
        outside this database (the proxy's STORY_DIR). Each entry has `visible` (shown by
        default) and, when hidden, `hidden_reason`: user | forgotten | abandoned | unrestorable."""
        active = self.active_story()
        files = {r[0]: r[1] for r in self.db.execute('SELECT clean_id, md5 FROM story_files')}
        files.update(extra_files or {})
        meta = {r[0]: r[1:] for r in self.db.execute(
            'SELECT clean_id,pinned_at,hidden,hidden_at,last_active_at FROM story_meta')}
        out = []
        for cid, name, created, observed, data in self.db.execute(
                'SELECT clean_id,name,created_at,observed_at,data FROM stories ORDER BY created_at'):
            out.append({'story_id': cid, 'name': name or default_story_name(created), 'user_named': bool(name),
                        'created_at': created, 'last_seen': observed,
                        'rooms': len(json.loads(data).get('smartArea', {}).get('value', [])),
                        'active': cid == active, 'restorable': cid in files, 'md5': files.get(cid)})
        # Files captured for stories whose map push we have not seen yet.
        known = {s['story_id'] for s in out}
        for cid, md5 in files.items():
            if cid not in known:
                created = created_from_clean_id(cid)
                out.append({'story_id': cid, 'name': default_story_name(created), 'user_named': False,
                            'created_at': created, 'last_seen': None, 'rooms': None, 'active': cid == active,
                            'restorable': True, 'md5': md5})
        for s in out:
            pinned_at, hidden, hidden_at, last_active = meta.get(s['story_id'], (None, None, None, None))
            s['pinned'] = pinned_at is not None
            s['pinned_at'] = pinned_at
            s['last_active_at'] = last_active
            s['visible'], s['hidden_reason'] = self._classify(s, hidden)
        return sorted(out, key=lambda s: s['created_at'] or 0)

    @staticmethod
    def _classify(s, hidden):
        """(visible, hidden_reason). The map in use and pinned maps are always shown; then the
        user's explicit hide/show wins; otherwise keep maps that are restorable or named."""
        if s['active'] or s['pinned']: return True, None
        if hidden == 2: return False, 'forgotten'
        if hidden == 1: return False, 'user'
        if hidden == 0 or s['restorable'] or s['user_named']: return True, None
        created, seen = s['created_at'], s['last_seen']
        if created is None or seen is None or seen - created < ABANDONED_SECONDS:
            return False, 'abandoned'  # built (e.g. started off-map) and dropped soon after
        return False, 'unrestorable'

    def _story_known(self, clean_id, extra_files=None):
        if not valid_clean_id(clean_id): raise ValueError('invalid story id')
        if clean_id in (extra_files or {}): return
        for table in ('stories', 'story_files', 'story_meta'):
            if self.db.execute(f'SELECT 1 FROM {table} WHERE clean_id=?', (clean_id,)).fetchone(): return
        raise ValueError('unknown story')

    def _meta(self, clean_id, **cols):
        self.db.execute('INSERT INTO story_meta(clean_id) VALUES (?) ON CONFLICT(clean_id) DO NOTHING', (clean_id,))
        for col, val in cols.items():  # col names come from this module only
            self.db.execute(f'UPDATE story_meta SET {col}=? WHERE clean_id=?', (val, clean_id))
        self.db.commit()

    def pin_story(self, clean_id, extra_files=None, now=None):
        """Mark a map as the user's 'home' map (one per floor; several may be pinned).
        Pinning also un-hides it."""
        self._story_known(clean_id, extra_files)
        self._meta(clean_id, pinned_at=int(now or time.time()), hidden=None, hidden_at=None)

    def unpin_story(self, clean_id, extra_files=None):
        self._story_known(clean_id, extra_files)
        self._meta(clean_id, pinned_at=None)

    def hide_story(self, clean_id, extra_files=None, now=None):
        self._story_known(clean_id, extra_files)
        row = self.db.execute('SELECT pinned_at FROM story_meta WHERE clean_id=?', (clean_id,)).fetchone()
        if row and row[0] is not None: raise ValueError('that map is pinned; unpin it first')
        self._meta(clean_id, hidden=1, hidden_at=int(now or time.time()))

    def unhide_story(self, clean_id, extra_files=None):
        """Show a map that was hidden (by the user or automatically)."""
        self._story_known(clean_id, extra_files)
        self._meta(clean_id, hidden=0, hidden_at=None)

    def forget_story(self, clean_id, extra_files=None, now=None):
        """DELETE: drop the bridge's copy of a map (latest push, revisions, labels, dock) and hide
        it. Captured map files (story_files table / proxy .gz) are never deleted, so a restorable
        map stays restorable and reappears with ?all=1."""
        self._story_known(clean_id, extra_files)
        if clean_id == self.active_story(): raise ValueError('that map is in use')
        row = self.db.execute('SELECT pinned_at FROM story_meta WHERE clean_id=?', (clean_id,)).fetchone()
        if row and row[0] is not None: raise ValueError('that map is pinned; unpin it first')
        for q in ('DELETE FROM stories WHERE clean_id=?', 'DELETE FROM map_revisions WHERE clean_id=?',
                  'DELETE FROM zone_labels WHERE story_id=?', "DELETE FROM state WHERE key='dock:' || ?"):
            self.db.execute(q, (clean_id,))
        self.current.pop(f'dock:{clean_id}', None)
        self._meta(clean_id, hidden=2, hidden_at=int(now or time.time()))

    def pinned_restore_target(self, restorable, from_id=None):
        """Which pinned map to offer after the robot replaced/dropped its map. restorable: ids
        with a captured file. Prefer the map that was just replaced if it is pinned, else the
        pinned map the robot used most recently (several floors may each have one)."""
        rows = [(cid, pinned, last) for cid, pinned, last in self.db.execute(
            'SELECT clean_id,pinned_at,last_active_at FROM story_meta WHERE pinned_at IS NOT NULL')
            if cid in restorable]
        if not rows: return None
        if from_id and any(cid == from_id for cid, _, _ in rows): return from_id
        return max(rows, key=lambda r: (r[2] or 0, r[1]))[0]

    def note_map_left(self, clean_id, now=None):
        if clean_id: self._meta(clean_id, last_active_at=int(now or time.time()))

    def get_story(self, clean_id):
        row = self.db.execute('SELECT data FROM stories WHERE clean_id=?', (clean_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def rename_story(self, clean_id, name):
        name = str(name).strip()
        if not name or len(name) > 64: raise ValueError('name must be 1-64 characters')
        if not self.db.execute('SELECT 1 FROM stories WHERE clean_id=?', (clean_id,)).fetchone():
            raise ValueError('unknown story')
        self.db.execute('UPDATE stories SET name=? WHERE clean_id=?', (name, clean_id)); self.db.commit()

    def active_story(self):
        return self.get_state('status').get('cleanId')

    def put_story_file(self, clean_id, blob):
        if not valid_clean_id(clean_id): raise ValueError('invalid story id')
        if not blob.startswith(b'\x1f\x8b'): raise ValueError('story file is not gzip')
        md5 = hashlib.md5(blob).hexdigest()
        self.db.execute('INSERT INTO story_files VALUES (?,?,?,?,?) ON CONFLICT(clean_id) DO UPDATE SET '
                        'md5=excluded.md5,size=excluded.size,captured_at=excluded.captured_at,blob=excluded.blob',
                        (clean_id, md5, len(blob), int(time.time()), blob))
        self.db.commit(); return md5

    def get_story_file(self, clean_id):
        row = self.db.execute('SELECT md5, blob FROM story_files WHERE clean_id=?', (clean_id,)).fetchone()
        return (row[0], bytes(row[1])) if row else None

    def revisions(self, map_id):
        return [dict(zip(('revision_id','observed_at','digest'),row)) for row in self.db.execute(
            'SELECT revision_id,observed_at,digest FROM map_revisions WHERE map_id=? ORDER BY revision_id DESC', (map_id,))]

    def prune_revisions(self, map_id, clean_id, now=None):
        """Bound one story's revisions (see revisions_to_keep). Legacy rows without a cleanId
        are pruned as their own group per mapId."""
        rows = self.db.execute('SELECT revision_id, observed_at FROM map_revisions WHERE map_id=? AND clean_id IS ? '
                               'ORDER BY revision_id DESC', (map_id, clean_id)).fetchall()
        keep = revisions_to_keep(rows, now or time.time())
        drop = [(rid,) for rid, _ in rows if rid not in keep]
        if drop: self.db.executemany('DELETE FROM map_revisions WHERE revision_id=?', drop)
        return len(drop)

    def story_revisions(self, clean_id):
        out = []
        for rid, at, digest, data in self.db.execute(
                'SELECT revision_id,observed_at,digest,data FROM map_revisions WHERE clean_id=? '
                'ORDER BY revision_id DESC', (clean_id,)):
            d = json.loads(data)
            out.append({'revision_id': rid, 'observed_at': at, 'digest': digest,
                        'rooms': len((d.get('smartArea') or {}).get('value', []) or []),
                        'zones': len(d.get('area') or [])})
        return out

    def get_revision(self, revision_id):
        row = self.db.execute('SELECT data FROM map_revisions WHERE revision_id=?', (revision_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def maps(self):
        return [{'map_id': row[0], 'observed_at': row[1],
                 'rooms': len(json.loads(row[2]).get('smartArea', {}).get('value', []))}
                for row in self.db.execute('SELECT map_id, observed_at, data FROM maps ORDER BY map_id')]

    def get_map(self, map_id=None):
        if map_id is None:
            row = self.db.execute('SELECT data FROM maps ORDER BY observed_at DESC LIMIT 1').fetchone()
        else:
            row = self.db.execute('SELECT data FROM maps WHERE map_id=?', (map_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def set_state(self, key, data):
        self.db.execute('INSERT INTO state VALUES (?,?) ON CONFLICT(key) DO UPDATE SET data=excluded.data', (key,json.dumps(data)))
        self.db.commit()
        self.current[key] = data

    def get_state(self, key):
        if key in self.current: return self.current[key]
        row = self.db.execute('SELECT data FROM state WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else {}

    def update_status(self, data):
        old = self.get_state('status')
        self.set_state('status', data)
        self.note_dock(data)
        # A run is active while the robot is in a working mode. cleanTime/cleanArea are
        # the robot's counters for the *current/last* run; they are only trusted if they
        # moved during the session (otherwise they are stale values from a previous run).
        idle_modes = {'charge','fullcharge','standby','sleep','idle','dormant'}
        mode = data.get('mode')
        latest = self._open_session()
        now = int(time.time()); cid = str(data.get('cleanId') or '')
        if mode in ACTIVE and not latest:
            self.db.execute('INSERT INTO sessions(started_at,clean_id,mode,map_id,area,duration) VALUES (?,?,?,?,?,?)',
                            (now,cid,mode,self.get_state('map_id').get('map_id'),
                             data.get('cleanArea'),data.get('cleanTime')))
        elif latest and mode in idle_modes:
            sid, _, _, start_area, start_time = latest
            area, dur = data.get('cleanArea'), data.get('cleanTime')
            # Store the delta only if the counters advanced; NULL means "unknown".
            area = area if area is not None and start_area is not None and area != start_area else None
            dur = dur if dur is not None and start_time is not None and dur != start_time else None
            self.db.execute('UPDATE sessions SET ended_at=?,area=?,duration=?,end_mode=? WHERE id=?',
                            (now,area,dur,mode,sid))
        self.db.commit()

    def _open_session(self):
        return self.db.execute('SELECT id,clean_id,mode,area,duration FROM sessions '
                               'WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1').fetchone()

    def history(self, limit=50):
        cols = ('id','started_at','ended_at','clean_id','mode','area','duration','map_id','end_mode')
        return [dict(zip(cols,row)) for row in self.db.execute(
            'SELECT id,started_at,ended_at,clean_id,mode,area,duration,map_id,end_mode FROM sessions '
            'ORDER BY id DESC LIMIT ?', (min(int(limit),500),))]

    # ---- event log (troubleshooting) -------------------------------------------
    EVENT_RETENTION_DAYS = 30

    def log_event(self, kind, summary, source=None, detail=None, at=None):
        at = at or time.time()
        self.db.execute('INSERT INTO events(at,kind,source,summary,detail) VALUES (?,?,?,?,?)',
                        (at, kind, source, summary[:300],
                         json.dumps(detail)[:4000] if detail is not None else None))
        self._events_since_prune = getattr(self, '_events_since_prune', 0) + 1
        if self._events_since_prune >= 500:
            self._events_since_prune = 0
            self.db.execute('DELETE FROM events WHERE at < ?', (at - self.EVENT_RETENTION_DAYS * 86400,))
        self.db.commit()

    def events(self, since=None, limit=200, kind=None):
        q, args = 'SELECT id,at,kind,source,summary,detail FROM events WHERE 1=1', []
        if since: q += ' AND at >= ?'; args.append(float(since))
        if kind: q += ' AND kind = ?'; args.append(kind)
        q += ' ORDER BY id DESC LIMIT ?'; args.append(min(int(limit), 2000))
        return [{'id': r[0], 'at': r[1], 'time': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r[1])),
                 'kind': r[2], 'source': r[3], 'summary': r[4],
                 'detail': json.loads(r[5]) if r[5] else None} for r in self.db.execute(q, args)]

    # ---- map replacement detection ---------------------------------------------
    def map_switch_expected(self, clean_id, seconds=300):
        """Record that we (or the app via the cloud) asked for a map change, so the
        resulting cleanId change is not flagged as the robot replacing its map."""
        self.set_state('map_switch_expected', {'clean_id': clean_id, 'until': time.time() + seconds})

    def check_map_change(self, status):
        """Return a dict describing an unexpected active-map change, else None.

        On the S8, starting a clean where the robot can't localise (e.g. off its map) makes it
        build a NEW map and make it active; a failed relocalisation drops the map entirely
        (cleanId ''). Both silently discard the saved map from the robot's point of view."""
        cid = status.get('cleanId')
        prev = self.get_state('active_map_seen').get('clean_id')
        if cid is None or cid == prev: return None
        self.set_state('active_map_seen', {'clean_id': cid, 'at': time.time()})
        if prev is None: return None  # first observation
        self.note_map_left(prev)  # remembers which pinned map was in use most recently
        exp = self.get_state('map_switch_expected')
        if exp and exp.get('clean_id') == cid and time.time() < exp.get('until', 0):
            return {'kind': 'expected', 'from': prev, 'to': cid}
        if cid == '':
            return {'kind': 'lost', 'from': prev, 'to': cid}
        new_t, old_t = created_from_clean_id(cid), created_from_clean_id(prev) if prev else None
        if new_t is not None and old_t is not None and new_t > old_t and time.time() - new_t < 3 * 3600:
            return {'kind': 'new_map', 'from': prev, 'to': cid}
        return {'kind': 'switched', 'from': prev, 'to': cid}

    def update_material(self, data): self.set_state('material', data)

    # ---- cleaning paths (finished runs) ------------------------------------------
    PATH_MAX_POINTS = 5000
    PATH_KEEP_RUNS = 30

    def save_path_run(self, run):
        """run: {path_id, story_id, started_at, ended_at, total, points}. Downsampled, capped."""
        from s8_path import downsample
        if not run or run.get('path_id') is None or not run.get('points'): return
        pts = downsample(run['points'], self.PATH_MAX_POINTS)
        self.db.execute('INSERT INTO path_runs VALUES (?,?,?,?,?,?) ON CONFLICT(path_id) DO UPDATE SET '
                        'story_id=excluded.story_id,started_at=excluded.started_at,ended_at=excluded.ended_at,'
                        'total=excluded.total,points=excluded.points',
                        (int(run['path_id']), run.get('story_id'), run.get('started_at'),
                         run.get('ended_at') or time.time(), int(run.get('total') or len(run['points'])),
                         json.dumps(pts, separators=(',', ':'))))
        self.db.execute('DELETE FROM path_runs WHERE path_id NOT IN '
                        '(SELECT path_id FROM path_runs ORDER BY ended_at DESC LIMIT ?)', (self.PATH_KEEP_RUNS,))
        self.db.commit()

    def last_path_run(self, story_id=None):
        q = 'SELECT path_id,story_id,started_at,ended_at,total,points FROM path_runs'
        args = ()
        if story_id is not None: q += ' WHERE story_id=?'; args = (story_id,)
        r = self.db.execute(q + ' ORDER BY ended_at DESC LIMIT 1', args).fetchone()
        if not r: return None
        return {'path_id': r[0], 'story_id': r[1], 'started_at': r[2], 'ended_at': r[3],
                'total': r[4], 'points': json.loads(r[5])}

    # ---- zone snapshots (undo) ----------------------------------------------
    def save_zone_snapshot(self, story_id, map_id, zones, reason=None):
        cur = self.db.execute('INSERT INTO zone_snapshots(story_id,map_id,taken_at,reason,zones) VALUES (?,?,?,?,?)',
                              (story_id, map_id, int(time.time()), reason, json.dumps(zones)))
        self.db.commit(); return cur.lastrowid

    def zone_snapshots(self, story_id, limit=20):
        return [{'id': r[0], 'taken_at': r[1], 'reason': r[2], 'zones': len(json.loads(r[3]))}
                for r in self.db.execute('SELECT id,taken_at,reason,zones FROM zone_snapshots WHERE story_id=? '
                                         'ORDER BY id DESC LIMIT ?', (story_id, limit))]

    def get_zone_snapshot(self, sid):
        r = self.db.execute('SELECT story_id,map_id,zones FROM zone_snapshots WHERE id=?', (sid,)).fetchone()
        return {'story_id': r[0], 'map_id': r[1], 'zones': json.loads(r[2])} if r else None

    @staticmethod
    def zone_geom(points):
        """Stable key for a zone: its rounded points (robot reports may differ by ~1 mm)."""
        return json.dumps([[int(round(x / 10)), int(round(y / 10))] for x, y in points])

    def set_zone_label(self, story_id, points, label):
        label = str(label or '').strip()
        if len(label) > 48: raise ValueError('label must be at most 48 characters')
        g = self.zone_geom(points)
        if label:
            self.db.execute('INSERT INTO zone_labels VALUES (?,?,?) ON CONFLICT(story_id,geom) DO UPDATE '
                            'SET label=excluded.label', (story_id, g, label))
        else:
            self.db.execute('DELETE FROM zone_labels WHERE story_id=? AND geom=?', (story_id, g))
        self.db.commit()

    def zone_labels(self, story_id):
        return {g: l for g, l in self.db.execute('SELECT geom,label FROM zone_labels WHERE story_id=?', (story_id,))}

    # ---- alerts ("feedback": stuck, brush clogged, lost, ...) ---------------
    def active_alerts(self):
        return [dict(zip(('id','source','code','category','message','raised_at'),r)) for r in self.db.execute(
            'SELECT id,source,code,category,message,raised_at FROM alerts WHERE cleared_at IS NULL ORDER BY id')]

    def alert_history(self, limit=50):
        return [dict(zip(('id','source','code','category','message','raised_at','cleared_at'),r)) for r in self.db.execute(
            'SELECT id,source,code,category,message,raised_at,cleared_at FROM alerts ORDER BY id DESC LIMIT ?',
            (min(int(limit),500),))]

    def _raise(self, source, code, raw=None, now=None):
        """Open an alert unless the same source/code is already open. Returns new row or None."""
        if self.db.execute('SELECT 1 FROM alerts WHERE source=? AND code=? AND cleared_at IS NULL',
                           (source, code)).fetchone():
            return None
        category, message = describe_code(source, code)
        now = now or int(time.time())
        cur = self.db.execute('INSERT INTO alerts(source,code,category,message,raw,raised_at) VALUES (?,?,?,?,?,?)',
                              (source, code, category, message, json.dumps(raw) if raw is not None else None, now))
        self.db.commit()
        return {'id': cur.lastrowid, 'source': source, 'code': code, 'category': category,
                'message': message, 'raised_at': now}

    def _clear(self, source, keep=(), now=None):
        q = 'UPDATE alerts SET cleared_at=? WHERE source=? AND cleared_at IS NULL'
        args = [now or int(time.time()), source]
        if keep:
            q += ' AND code NOT IN (%s)' % ','.join('?'*len(keep)); args += list(keep)
        n = self.db.execute(q, args).rowcount; self.db.commit(); return n

    def track_status_alerts(self, status, now=None):
        """errorState is a list of active codes; [0] = OK. Also infer 'lost' (map dropped)."""
        new = []
        codes = [int(c) for c in (status.get('errorState') or []) if str(c).lstrip('-').isdigit() and int(c) != 0]
        for c in codes:
            a = self._raise('errorState', c, status, now)
            if a: new.append(a)
        self._clear('errorState', keep=codes, now=now)
        # Observed failure mode: after a reboot mid-clean the robot reported cleanId '' and
        # pos [0,0] (no map loaded / relocation lost). Not an errorState, so infer it.
        lost = status.get('cleanId') == '' and list(status.get('pos') or []) == [0, 0]
        if lost:
            a = self._raise('inferred', LOST_CODE, status, now)
            if a: new.append(a)
        else:
            self._clear('inferred', keep=(), now=now)
        return new

    def track_notice(self, notice, now=None):
        """infoType 20003 notification: {"level","code","title","msg":{"code","message"}}."""
        msg = notice.get('msg') if isinstance(notice.get('msg'), dict) else {}
        code = msg.get('code', notice.get('code'))
        try: code = int(code)
        except (TypeError, ValueError): return None
        if code == 0: return None
        a = self._raise('notice', code, notice, now)
        # Notices are one-shot; close immediately so the same code can fire again later.
        if a: self.db.execute('UPDATE alerts SET cleared_at=? WHERE id=?', (a['raised_at'], a['id'])); self.db.commit()
        return a

    def reset_material(self, name):
        if name not in ('filter','mainBrush','sideBrush','sensor'): raise ValueError('unknown consumable')
        value = self.get_state('material').get(name+'Consume')
        if value is None: raise ValueError('no consumable reading yet')
        self.db.execute('INSERT INTO consumables VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET baseline=excluded.baseline,reset_at=excluded.reset_at',
                        (name,float(value),int(time.time())))
        self.db.commit()

    def materials(self):
        src = self.get_state('material')
        baseline = {r[0]:r[1] for r in self.db.execute('SELECT name,baseline FROM consumables')}
        result = {}
        for name in ('filter','mainBrush','sideBrush','sensor'):
            total, consumed = src.get(name+'Total'), src.get(name+'Consume')
            if total is not None and consumed is not None and total > 0:
                # Robot reports cumulative consumed; locally reset by storing baseline.
                used = max(0, float(consumed)-baseline.get(name,0))
                result[name] = {'remaining_percent': round(max(0,100*(1-used/total)),1),
                                'total': total, 'robot_consumed': consumed,
                                'local_reset_baseline': baseline.get(name,0)}
        return result
