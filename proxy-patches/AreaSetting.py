"""Local per-room settings for the S8: answer the robot's getAreaSetting from the S8 bridge.

360 keeps room names and per-room suction / water / passes (and the rooms a room clean uses,
`activeIds`) in its cloud. After a 26100 push ({"cmd": "areaModify"} or {"cmd": "start"}) the
robot fetches them:
    POST https://q.smart.360.cn/clean/record/getAreaSetting   devType=3&sn=<serial>&cleanId=<cleanId>
    -> {"errno": 0, "errmsg": "success", "data": {"areaSetting": "<JSON string>"}}

Mode "merge" (AREA_SETTING_MODE=merge; 360 must be reachable; keeps app edits working):
  * request():  lets the fetch go to 360.
  * response(): reports 360's answer to the bridge (POST /api/proxy/area_setting?cleanId=...).
                The bridge records it (so app edits are seen; an app edit made after an HA edit
                wins for that field) and, if HA changed anything or picked rooms for a room clean,
                returns merged settings that replace 360's answer. Otherwise 360's answer stands.
  * error():    if 360 is unreachable, answers from the bridge instead.

Mode "local" (default; cloud independence: 360 is not asked when the bridge has HA-made settings):
  * request():  asks the bridge (GET /api/proxy/area_setting?cleanId=...) for an answer. If the
                bridge holds HA-made settings for that map (200), the robot gets them and the
                request never reaches 360. If not (204), or the bridge is down, it goes to 360.
  * response(): when 360 answered, reports the answer to the bridge
                (POST /api/proxy/area_setting?cleanId=...) so the bridge's copy follows app edits.
  Caveat: while HA-made settings exist, app edits and app room-clean selections are not seen.
If the bridge is unreachable the robot always gets 360's normal answer (fail open).

Wiring (python/HttpHandler.py, next to StoryFiles):
    import AreaSetting
    def request(echo_server, flow):
        if StoryFiles.request(flow):
            return
        if AreaSetting.request(flow):
            return
        ...
    def response(echo_server, flow):
        StoryFiles.response(flow)
        AreaSetting.response(flow)
        ...
    # optional, for merge-mode fallback when 360 is unreachable (mitmproxy `error` hook):
    def error(echo_server, flow):
        AreaSetting.error(flow)
Environment: S8_BRIDGE_URL (default http://127.0.0.1:8787), S8_BRIDGE_TOKEN_FILE (only needed if
the bridge is bound beyond loopback), AREA_SETTING_MODE=local|merge|off (default local).
"""
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from mitmproxy import http

_LOGGER = logging.getLogger(__name__)
PATH = "/clean/record/getAreaSetting"
BRIDGE = os.environ.get("S8_BRIDGE_URL", "http://127.0.0.1:8787").rstrip("/")
MODE = os.environ.get("AREA_SETTING_MODE", "local").lower()
TIMEOUT = 3  # seconds; the robot's own HTTP timeout is longer, and we fail open
CLEAN_ID = re.compile(r"^[A-Za-z0-9]+-\d{1,12}$")
_TOKEN_FILE = os.environ.get("S8_BRIDGE_TOKEN_FILE")


def _headers():
    h = {"Accept": "application/json"}
    if _TOKEN_FILE:
        try:
            h["Authorization"] = "Bearer " + open(_TOKEN_FILE).read().strip()
        except OSError as e:
            _LOGGER.error(f"Bridge token unreadable: {e}")
    return h


def _clean_id(flow: http.HTTPFlow):
    if flow.request.method != "POST" or flow.request.path.split("?", 1)[0] != PATH:
        return None
    try:
        params = urllib.parse.parse_qs(flow.request.get_text(strict=False) or "", keep_blank_values=True)
    except ValueError:
        return None
    cid = (params.get("cleanId") or [""])[0]
    return cid if CLEAN_ID.match(cid) else None


def _bridge(method, clean_id, body=None):
    """(status, parsed JSON or None) from the bridge, or (None, None) if it is unreachable."""
    url = f"{BRIDGE}/api/proxy/area_setting?cleanId={urllib.parse.quote(clean_id)}"
    headers = _headers()
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        _LOGGER.error(f"Bridge {method} area_setting failed: HTTP {e.code}")
        return e.code, None
    except (OSError, ValueError) as e:
        _LOGGER.error(f"Bridge unreachable for area_setting ({e}); using 360's answer")
        return None, None


def _answer(flow: http.HTTPFlow, envelope: dict) -> None:
    text = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    if flow.response is None:
        flow.response = http.Response.make(200, text.encode(), {"Content-Type": "application/json;charset=UTF-8"})
    else:
        flow.response.set_text(text)
        flow.response.headers["Content-Length"] = str(len(flow.response.raw_content or b""))
    flow.response.headers["X-S8-Local"] = "1"


def _valid(envelope) -> bool:
    return (isinstance(envelope, dict) and envelope.get("errno") == 0
            and isinstance((envelope.get("data") or {}).get("areaSetting"), str))


def request(flow: http.HTTPFlow) -> bool:
    """Answer getAreaSetting locally when the bridge has settings for the map. True if handled."""
    clean_id = _clean_id(flow)
    if not clean_id or MODE != "local":
        return False
    status, envelope = _bridge("GET", clean_id)
    if status == 200 and isinstance(envelope, dict) and _valid(envelope):
        _answer(flow, envelope)
        _LOGGER.warning(f"Served area settings for {clean_id} from the bridge")
        return True
    return False  # 204 (no local settings) or bridge trouble: let 360 answer


def response(flow: http.HTTPFlow) -> None:
    """Record 360's answer in the bridge (and in merge mode, replace it with the merged one)."""
    clean_id = _clean_id(flow)
    if not clean_id or MODE == "off" or not flow.response or flow.response.status_code != 200:
        return
    if flow.response.headers.get("X-S8-Local") == "1":
        return
    body = flow.response.get_content(strict=False) or b""
    status, result = _bridge("POST", clean_id, body)
    if status != 200 or not isinstance(result, dict):
        return
    _LOGGER.info(f"Recorded 360 area settings for {clean_id}: {result.get('rooms')} rooms")
    if MODE == "merge" and _valid(result.get("override")):
        _answer(flow, result["override"])
        _LOGGER.warning(f"Replaced 360 area settings for {clean_id} with the bridge's merged copy")


def error(flow: http.HTTPFlow) -> None:
    """360 unreachable (merge mode): answer from the bridge if it has settings for the map."""
    clean_id = _clean_id(flow)
    if not clean_id or MODE == "off" or flow.response is not None:
        return
    status, envelope = _bridge("GET", clean_id)
    if status == 200 and isinstance(envelope, dict) and _valid(envelope):
        _answer(flow, envelope)
        flow.error = None
        _LOGGER.warning(f"360 unreachable; served area settings for {clean_id} from the bridge")
