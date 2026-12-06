"""Local stand-in for 360's registration cloud (see docs/CLOUD_INDEPENDENCE.md).

Answers the robot's start-up HTTP calls without 360:
    GET  /list/get            -> "<ip>:<port>\\n<ip>:<port>"   (push/TCP endpoints)
    POST /clean/dev/register  -> {"errno":0,...,"data":{"bindStatus":1,"pushKey":..,"sid":..}}
    POST /clean/dev/sync      -> {"errno":0,...,"data":{"bindStatus":1,"setting":"<JSON string>"}}
    commonconfig / consume / modelalias calls -> {"errno":0,"errmsg":"success","data":{}}

S8_CLOUD_MODE (default off):
  off       pure relay; this addon does nothing.
  fallback  relay to 360; answer locally only when upstream fails (mitmproxy `error` hook,
            or a 5xx / non-JSON answer in `response`). Successful 360 register answers are
            recorded so a later local answer reuses the pushKey the robot already knows.
  local     answer locally in `request`; 360 is never contacted for these paths.

The generated pushKey/sid are persisted in S8_CLOUD_STATE (JSON; default
/data/s8_local_cloud.json) so they survive proxy restarts. pushKey[:16] is the AES-CBC key for
push frames; EchoServer picks it up from the register answer through HttpHandler's existing
_handle_register_response (mitmproxy runs the response hook for flows answered in `request`).

Wiring (python/HttpHandler.py):
    import LocalCloud
    def request(echo_server, flow):
        if StoryFiles.request(flow): return
        LocalCloud.request(flow)          # sets flow.response in local mode; keep processing
        ...
    def response(echo_server, flow):
        LocalCloud.response(flow)         # first, so later handlers see the final answer
        ...
    def error(echo_server, flow):
        if LocalCloud.error(flow): response(echo_server, flow)
Env: S8_CLOUD_MODE, S8_CLOUD_STATE, S8_PROXY_IP (fallback LOCAL_PROXY_IP), S8_PUSH_PORT (80),
     S8_SYNC_SETTING (JSON string for /clean/dev/sync's data.setting).
"""
import json
import logging
import os
import secrets
import threading
from mitmproxy import http

_LOGGER = logging.getLogger(__name__)
MODE = os.environ.get("S8_CLOUD_MODE", "off").lower()
STATE_FILE = os.environ.get("S8_CLOUD_STATE", "/data/s8_local_cloud.json")
PROXY_IP = os.environ.get("S8_PROXY_IP") or os.environ.get("LOCAL_PROXY_IP", "192.168.0.254")
PUSH_PORT = os.environ.get("S8_PUSH_PORT", "80")
SYNC_SETTING = os.environ.get("S8_SYNC_SETTING", '{"mapIntv":5}')
CONFIG_MARKERS = ("commonconfig", "consume", "modelalias")
_LOCK = threading.Lock()


def _path(flow) -> str:
    return flow.request.path.split("?", 1)[0]


def kind(flow):
    """Which local answer a request needs, or None if it is not ours."""
    p = _path(flow)
    if p.startswith("/list/get"):
        return "list"
    if p == "/clean/dev/register":
        return "register"
    if p == "/clean/dev/sync":
        return "sync"
    low = p.lower()
    if any(m in low for m in CONFIG_MARKERS):
        return "config"
    return None


def load_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    d = os.path.dirname(STATE_FILE)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE_FILE)


def credentials() -> dict:
    """Persisted {pushKey, sid}, generating and saving them on first use."""
    with _LOCK:
        st = load_state()
        if not (isinstance(st.get("pushKey"), str) and len(st["pushKey"]) >= 16 and st.get("sid")):
            st["pushKey"] = secrets.token_hex(16)
            st["sid"] = secrets.token_hex(16)
            _save_state(st)
            _LOGGER.warning("Generated a new local pushKey/sid")
        return {"pushKey": st["pushKey"], "sid": st["sid"]}


def record_cloud_register(text: str) -> bool:
    """Keep 360's pushKey/sid so a later local answer matches what the robot uses."""
    try:
        env = json.loads(text)
        data = env["data"]
        key, sid = data["pushKey"], data["sid"]
    except (ValueError, KeyError, TypeError):
        return False
    if env.get("errno") != 0 or not isinstance(key, str) or len(key) < 16 or not sid:
        return False
    with _LOCK:
        st = load_state()
        if st.get("pushKey") != key or st.get("sid") != sid:
            st.update(pushKey=key, sid=sid)
            _save_state(st)
    return True


def body(k: str):
    """(content bytes, content type) for a local answer of kind k."""
    if k == "list":
        ep = f"{PROXY_IP}:{PUSH_PORT}"
        return f"{ep}\n{ep}".encode(), "text/plain;charset=UTF-8"
    if k == "register":
        data = {"bindStatus": 1, **credentials()}
    elif k == "sync":
        data = {"bindStatus": 1, "setting": SYNC_SETTING}
    else:
        data = {}
    env = {"errno": 0, "errmsg": "success", "data": data}
    return json.dumps(env, separators=(",", ":")).encode(), "application/json;charset=UTF-8"


def _answer(flow, k: str) -> None:
    content, ctype = body(k)
    flow.response = http.Response.make(200, content, {"Content-Type": ctype})
    flow.response.headers["X-S8-Local"] = "1"
    _LOGGER.warning(f"Answered {_path(flow)} locally ({MODE})")


def _upstream_failed(flow) -> bool:
    r = flow.response
    if r is None or r.status_code >= 500:
        return True
    if kind(flow) == "list":
        return ":" not in (r.get_content(strict=False) or b"").decode(errors="replace")
    try:
        env = json.loads(r.get_content(strict=False) or b"")
    except ValueError:
        return True
    return not isinstance(env, dict)


def request(flow) -> bool:
    """Local mode: answer before 360 is contacted. True if answered."""
    k = kind(flow)
    if MODE != "local" or not k:
        return False
    _answer(flow, k)
    return True


def response(flow) -> None:
    """Fallback mode: replace a failed 360 answer; record 360's register credentials."""
    k = kind(flow)
    if MODE not in ("fallback", "local") or not k or flow.response is None:
        return
    if flow.response.headers.get("X-S8-Local") == "1":
        return
    if MODE == "fallback" and _upstream_failed(flow):
        _answer(flow, k)
        return
    if k == "register" and flow.response.status_code == 200:
        record_cloud_register((flow.response.get_content(strict=False) or b"").decode(errors="replace"))


def error(flow) -> bool:
    """Fallback/local: 360 unreachable or timed out -> answer locally. True if answered."""
    k = kind(flow)
    if MODE not in ("fallback", "local") or not k or flow.response is not None:
        return False
    _answer(flow, k)
    flow.error = None
    return True
