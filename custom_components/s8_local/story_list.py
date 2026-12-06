"""Pure helpers for the saved-map (multi-story) list. No Home Assistant imports, so the bridge's
unit tests can exercise them directly."""

PIN_MARK = '📌 '


def selectable(stories):
    """Maps offered in the select: visible ones that can be switched to (or are in use),
    pinned first, then oldest first."""
    out = [s for s in stories or [] if s.get('visible', True) and (s.get('restorable') or s.get('active'))]
    return sorted(out, key=lambda s: (not s.get('pinned'), s.get('created_at') or 0))


def label(s, stories):
    """Unique option text; pinned maps are marked. Duplicate names get an id suffix."""
    names = [x['name'] for x in stories]
    text = s['name'] if names.count(s['name']) == 1 else f"{s['name']} ({s['story_id'][-10:]})"
    return PIN_MARK + text if s.get('pinned') else text


def find_map(stories, target):
    """Saved maps matching an id, a name, or a select label; no target = the map in use."""
    if not target: return [s for s in stories if s.get('active')]
    target = str(target).strip()
    if target.startswith(PIN_MARK.strip()): target = target[len(PIN_MARK.strip()):].strip()
    exact = [s for s in stories if target == s['story_id']]
    return exact or [s for s in stories if target == s['name']]
