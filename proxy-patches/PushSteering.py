"""Steer the S8 away from the TLS (port 443) push channel.

/list/get answers with newline-separated "<host>:<port>" push endpoints, e.g. a TLS
"<a>:443" first and a plain "<b>:80" second. When the TLS channel is used, local
commands cannot be injected until the robot falls back to port 80. With
S8_FORCE_PLAIN_PUSH (default true) only plain port-80 endpoints are kept; if 360 sent
none, each :443 entry is rewritten to the same host on :80.
"""
import logging
import os

_LOGGER = logging.getLogger(__name__)

PLAIN_PORT = 80
TLS_PORT = 443


def enabled() -> bool:
  return os.environ.get("S8_FORCE_PLAIN_PUSH", "true").strip().lower() not in ("0", "false", "no", "off")


def parse(text: str) -> list:
  """[(host, port)] for every well-formed "host:port" line, in order."""
  out = []
  for line in (text or "").splitlines():
    host, sep, port = line.strip().rpartition(":")
    if sep and host and port.isdigit():
      out.append((host, int(port)))
  return out


def plain_endpoints(text: str) -> list:
  """Endpoints with :443 removed (or turned into :80 if nothing else is left), deduped."""
  eps = parse(text)
  plain = [e for e in eps if e[1] != TLS_PORT]
  if not plain:
    plain = [(h, PLAIN_PORT) for h, p in eps if p == TLS_PORT]
  seen, out = set(), []
  for e in plain:
    if e not in seen:
      seen.add(e)
      out.append(e)
  return out


def steer(text: str, force=None) -> str:
  """Rewritten /list/get body (same newline layout); unchanged if disabled or no change."""
  if force is None:
    force = enabled()
  eps = parse(text)
  if not force or not any(p == TLS_PORT for _, p in eps):
    return text
  plain = plain_endpoints(text)
  dropped = [f"{h}:{p}" for h, p in eps if p == TLS_PORT]
  if any(p != TLS_PORT for _, p in eps):
    _LOGGER.warning(f"S8_FORCE_PLAIN_PUSH: dropping TLS push endpoint(s) {dropped}")
  else:
    _LOGGER.warning(f"S8_FORCE_PLAIN_PUSH: no plain endpoint offered; rewriting {dropped} to :{PLAIN_PORT}")
  # Keep the two-line layout the robot expects (primary + backup).
  lines = [f"{h}:{p}" for h, p in plain]
  if len(lines) == 1 and len(eps) > 1:
    lines.append(lines[0])
  return "\n".join(lines)


def is_push_ip(host, push_ips) -> bool:
  return bool(host) and (host in (push_ips or ()) or host.startswith("101.198.") or host == "104.192.110.240")


def looks_like_tls(data: bytes) -> bool:
  """TLS record header (ClientHello): 0x16 0x03 0x00-0x03."""
  return len(data) > 2 and data[0] == 0x16 and data[1] == 0x03 and data[2] <= 0x03


def tls_port_decision(addr, data: bytes, push_ips, force=None) -> str:
  """For a robot connection to a push IP on :443: "redirect" (plain push protocol, send it
  to the local listener) or "pass" (TLS, too short to tell, or not a push IP)."""
  if force is None:
    force = enabled()
  if not force or not addr or addr[1] != TLS_PORT or not is_push_ip(addr[0], push_ips):
    return "pass"
  if len(data) < 3 or looks_like_tls(data):
    return "pass"
  return "redirect"
