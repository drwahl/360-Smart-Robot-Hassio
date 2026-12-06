"""S8 schedule (timer) model. Confirmed on the S8 by capturing the 360 app:

  21002 {}                      -> robot replies {"timeZone": -7.0, "value": [entry, ...]}
  21001 {"timeZone", "value", "appendMode": false}  -> replaces the whole list on the robot

Entry fields that matter:
  unlock      on/off switch for a cleaning schedule (app toggle flips only this)
  active      False marks the do-not-disturb window (app keeps it in the same list)
  period      weekdays [0..6] for a repeating schedule; [] for a one-off
  startTime   seconds after local midnight (repeating / DND) or a unix timestamp (one-off)
  endTime     DND end (seconds after midnight); 0 for one-offs; 82800 seen on repeating ones
  cleanTimes  passes, cleanWater mop water level, workNoisy suction, smartAreaIds rooms

Pure functions only; the bridge does the I/O.
"""
import copy
import time

DAY = 86400
# Fields copied from app-created entries so robot-side parsing sees the same shape.
ENTRY_DEFAULTS = {'active': True, 'unlock': True, 'workNoisy': 'auto', 'priority': 0, 'mapId': 0,
                  'cleanAreas': [], 'smartAreaIds': [], 'cleanMode': 0, 'cleanTimes': 1,
                  'cleanWater': 2, 'isAttrOn': 0, 'activeIdAttr': None, 'orderClean': False,
                  'closeSrc': 'null'}
SUCTION = ('quiet', 'auto', 'strong', 'max')


def is_dnd(e): return e.get('active') is False


def is_one_off(e): return not e.get('period') and not is_dnd(e)


def hhmm(sec): return f'{int(sec) // 3600 % 24:02d}:{int(sec) % 3600 // 60:02d}'


def parse_hhmm(s):
    try:
        h, m = str(s).split(':')[:2]; h, m = int(h), int(m)
    except ValueError: raise ValueError('time must be HH:MM')
    if not (0 <= h < 24 and 0 <= m < 60): raise ValueError('time must be HH:MM')
    return h * 3600 + m * 60


DAYS = ('sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat')  # app order 0..6 (assumed Sunday=0)


def describe(index, e):
    """Human/HA-friendly view of one robot entry."""
    if is_dnd(e):
        return {'index': index, 'type': 'do_not_disturb', 'start': hhmm(e['startTime']),
                'end': hhmm(e['endTime']), 'enabled': bool(e.get('unlock'))}
    out = {'index': index, 'enabled': bool(e.get('unlock')), 'passes': e.get('cleanTimes'),
           'water': e.get('cleanWater'), 'suction': e.get('workNoisy'),
           'rooms': list(e.get('smartAreaIds') or [])}
    if is_one_off(e):
        out.update(type='once', at=int(e['startTime']))
    else:
        out.update(type='repeat', time=hhmm(e['startTime']), days=[DAYS[d] for d in e.get('period') or []])
    return out


def _validate(body, existing=None):
    """Build/patch a cleaning entry from an HA request body."""
    e = copy.deepcopy(existing) if existing else dict(ENTRY_DEFAULTS)
    if 'days' in body or 'time' in body:
        days = body.get('days', [DAYS[d] for d in e.get('period') or []])
        if not isinstance(days, list) or not days or any(d not in DAYS for d in days):
            raise ValueError(f'days must be a non-empty list of {DAYS}')
        e['period'] = sorted({DAYS.index(d) for d in days})
        if 'time' in body: e['startTime'] = parse_hhmm(body['time'])
        elif e.get('startTime', 0) >= DAY: raise ValueError('time is required when converting to repeating')
        e['endTime'] = existing.get('endTime', 82800) if existing and existing.get('period') else 82800
    if 'at' in body:  # one-off
        at = int(body['at'])
        if at <= time.time(): raise ValueError('one-off time must be in the future')
        e.update(period=[], startTime=at, endTime=0)
    if 'enabled' in body:
        if type(body['enabled']) is not bool: raise ValueError('enabled must be true/false')
        e['unlock'] = body['enabled']
    if 'passes' in body:
        if body['passes'] not in (1, 2): raise ValueError('passes must be 1 or 2')
        e['cleanTimes'] = body['passes']
    if 'water' in body:
        if body['water'] not in (0, 1, 2, 3): raise ValueError('water must be 0-3')
        e['cleanWater'] = body['water']
    if 'suction' in body:
        if body['suction'] not in SUCTION: raise ValueError(f'suction must be one of {SUCTION}')
        e['workNoisy'] = body['suction']
    if 'rooms' in body:
        rooms = body['rooms']
        if not isinstance(rooms, list) or not all(type(r) is int and 0 <= r < 64 for r in rooms):
            raise ValueError('rooms must be a list of room ids')
        e['smartAreaIds'] = sorted(set(rooms))
    if 'startTime' not in e or ('period' not in e):
        raise ValueError('a new schedule needs either time+days or at')
    e['active'] = True  # cleaning entries are always active; only DND uses active=false
    return e


def apply(current, op, index=None, body=None):
    """Return the new value list for op in {add, update, delete, set_dnd}. Never drops DND."""
    value = copy.deepcopy(current.get('value') or [])
    body = body or {}
    if op == 'add':
        value.insert(_dnd_position(value), _validate(body))
    elif op in ('update', 'delete'):
        if type(index) is not int or not 0 <= index < len(value): raise ValueError('no such schedule')
        if is_dnd(value[index]): raise ValueError('use set_dnd for the do-not-disturb entry')
        if op == 'delete': del value[index]
        else: value[index] = _validate(body, value[index])
    elif op == 'set_dnd':
        i = next((k for k, e in enumerate(value) if is_dnd(e)), None)
        if i is None: raise ValueError('robot has no do-not-disturb entry to edit')
        d = value[i]
        if 'start' in body: d['startTime'] = parse_hhmm(body['start'])
        if 'end' in body: d['endTime'] = parse_hhmm(body['end'])
        if 'enabled' in body:
            if type(body['enabled']) is not bool: raise ValueError('enabled must be true/false')
            d['unlock'] = body['enabled']
    else:
        raise ValueError('unknown schedule operation')
    if sum(is_dnd(e) for e in value) != sum(is_dnd(e) for e in current.get('value') or []):
        raise ValueError('refusing: do-not-disturb entry would be lost')
    return value


def _dnd_position(value):
    """The app keeps DND last; insert new entries before it."""
    for i, e in enumerate(value):
        if is_dnd(e): return i
    return len(value)


def write_payload(current, value):
    return {'timeZone': current.get('timeZone'), 'value': value, 'appendMode': False}


# ---- stable identity ------------------------------------------------------------
# The robot's list has no ids, and HA needs a stable key per schedule so that deleting
# schedule 1 doesn't move schedule 2 onto schedule 1's switch. The bridge remembers the
# previous list's (id, signature) records and re-matches every read against them.
DND_ID = 'dnd'


def signature(pos, e):
    """What identifies a cleaning entry: type, start (seconds/unix ts), weekdays, position
    among the cleaning entries. The on/off switch and clean options are deliberately left out."""
    return {'type': 'once' if is_one_off(e) else 'repeat', 'start': int(e.get('startTime') or 0),
            'period': sorted(e.get('period') or []), 'pos': pos}


def new_id(sig, taken):
    """Short id derived from the entry's content when first seen (deterministic, so a bridge
    whose state was wiped regenerates the same ids for unedited entries)."""
    import hashlib
    base = hashlib.sha1(f"{sig['type']}|{sig['start']}|{','.join(map(str, sig['period']))}".encode()).hexdigest()[:8]
    i, out = 1, base
    while out in taken or out == DND_ID:
        i += 1; out = f'{base}-{i}'
    return out


def _score(old, new):
    """Overlap between a remembered record and a fresh entry (0 = never the same schedule).
    3: identical type/time/days (only the toggle or clean options changed, or it moved position);
    2: same type, position and days (time edited in place);
    1: same type and position, or same type/time-of-day/days (edited at another position)."""
    if old['type'] != new['type']: return 0
    same_time = old['start'] == new['start']
    same_days = old['period'] == new['period']
    same_pos = old['pos'] == new['pos']
    if same_time and same_days: return 3
    if same_pos and same_days: return 2
    if same_pos: return 1
    if new['type'] == 'repeat' and same_days and old['start'] % DAY == new['start'] % DAY: return 1
    return 0


def assign_ids(previous, value):
    """Return (ids, records) for the robot's `value` list.

    previous: records from the last call ([{'id', 'type', 'start', 'period', 'pos'}, ...]).
    ids[i] is the id for value[i] ('dnd' for the do-not-disturb entry). Matching is greedy by
    best overlap (see _score), preferring the closest position on ties, so every entry keeps its
    id across edits of other entries, and an edited entry keeps its own id."""
    previous = [r for r in previous or [] if isinstance(r, dict) and r.get('id')]
    cleaning = [(i, signature(pos, e)) for pos, (i, e) in
                enumerate((i, e) for i, e in enumerate(value) if not is_dnd(e))]
    ids = [DND_ID if is_dnd(e) else None for e in value]
    pairs = sorted(((_score(r, sig), -abs(r['pos'] - sig['pos']), -k, -j, k, j)
                    for k, r in enumerate(previous) for j, (_, sig) in enumerate(cleaning)), reverse=True)
    used_old, used_new = set(), set()
    for score, _, _, _, k, j in pairs:
        if score == 0: break
        if k in used_old or j in used_new: continue
        used_old.add(k); used_new.add(j)
        ids[cleaning[j][0]] = previous[k]['id']
    taken = {x for x in ids if x}
    records = []
    for i, sig in cleaning:
        if ids[i] is None:
            nid = new_id(sig, taken); ids[i] = nid; taken.add(nid)
        records.append(dict(sig, id=ids[i]))
    return ids, records
