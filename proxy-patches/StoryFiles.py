"""Multi-story map file capture and local serving for the S8.

On a cloud-initiated changeMap (infoType 21025) the robot downloads an opaque gzip
blob from Aliyun OSS (`usw-clean-smartiot.oss-*.aliyuncs.com/<cleanId>?...`).
This module:
  * captures every such download into STORY_DIR/<cleanId>.gz (+ .md5), and
  * serves a locally stored copy when the robot requests the reserved local URL
    https://<OSS host>/<cleanId>?s8local=1, so restore works without 360's OSS.
The robot already trusts the mitm CA for that host, so we keep HTTPS + real hostname.
"""
import hashlib
import json
import logging
import os
import re
import time
from mitmproxy import http

_LOGGER = logging.getLogger(__name__)
STORY_DIR = os.environ.get("STORY_DIR", "/root/data/stories")
OSS_HOST = re.compile(r"^[a-z0-9-]+-clean-smartiot\.oss-[a-z0-9-]+\.aliyuncs\.com$")
CLEAN_ID = re.compile(r"^/([A-Za-z0-9]+-\d{1,12})$")


def _match(flow: http.HTTPFlow):
    if flow.request.method != "GET" or not OSS_HOST.match(flow.request.pretty_host):
        return None
    m = CLEAN_ID.match(flow.request.path.split("?", 1)[0])
    return m.group(1) if m else None


def request(flow: http.HTTPFlow) -> bool:
    """Serve a local copy for local-restore URLs. Returns True if handled."""
    clean_id = _match(flow)
    if not clean_id or flow.request.query.get("s8local") != "1":
        return False
    path = os.path.join(STORY_DIR, clean_id + ".gz")
    if not os.path.isfile(path):
        _LOGGER.error(f"Local story file missing for {clean_id}")
        flow.response = http.Response.make(404, b"not found")
        return True
    blob = open(path, "rb").read()
    flow.response = http.Response.make(200, blob, {
        "Content-Type": "application/octet-stream",
        "ETag": '"' + hashlib.md5(blob).hexdigest().upper() + '"',
        "X-S8-Local": "1"})
    _LOGGER.warning(f"Served local story file {clean_id} ({len(blob)} bytes)")
    return True


def response(flow: http.HTTPFlow) -> None:
    """Capture story files the robot fetches from 360's OSS."""
    clean_id = _match(flow)
    if not clean_id or not flow.response or flow.response.status_code != 200:
        return
    if flow.response.headers.get("X-S8-Local") == "1":
        return
    blob = flow.response.get_content(strict=False) or b""
    if not blob.startswith(b"\x1f\x8b"):
        _LOGGER.warning(f"Story download for {clean_id} is not gzip; not stored")
        return
    md5 = hashlib.md5(blob).hexdigest()
    etag = flow.response.headers.get("ETag", "").strip('"').lower()
    if etag and etag != md5:
        _LOGGER.error(f"Story download md5 {md5} != ETag {etag}; not stored")
        return
    os.makedirs(STORY_DIR, mode=0o700, exist_ok=True)
    tmp = os.path.join(STORY_DIR, f".{clean_id}.tmp")
    with open(tmp, "wb") as f:
        f.write(blob)
    os.chmod(tmp, 0o600)
    os.replace(tmp, os.path.join(STORY_DIR, clean_id + ".gz"))
    # Non-secret sidecar so the (unprivileged) bridge can list restorable stories.
    meta = os.path.join(STORY_DIR, clean_id + ".json")
    with open(meta + ".tmp", "w") as f:
        json.dump({"clean_id": clean_id, "md5": md5, "size": len(blob),
                   "host": flow.request.pretty_host, "captured_at": int(time.time())}, f)
    os.chmod(meta + ".tmp", 0o644)
    os.replace(meta + ".tmp", meta)
    _LOGGER.warning(f"Captured story file {clean_id} ({len(blob)} bytes, md5 {md5})")
