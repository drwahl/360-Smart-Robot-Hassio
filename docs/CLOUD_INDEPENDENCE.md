# Cloud independence for the 360 S8

Status of running the S8 without 360's cloud (see TODO.md "Cloud independence").
All values below are placeholders; never commit real keys, IPs or serials.

## 1. What the robot needs from "the cloud"

### 1.1 HTTP registration (port 80, via mitmproxy)
| Call | Local answer |
|------|--------------|
| `/list/get` | plain text, two lines: `<proxy_ip>:80\n<proxy_ip>:80` (push/TCP server endpoints) |
| `/clean/dev/register` | `{"errno":0,"errmsg":"success","data":{"bindStatus":1,"pushKey":"<32 hex>","sid":"<sid>"}}` |
| `/clean/dev/sync` | `{"errno":0,"errmsg":"success","data":{"bindStatus":1,"setting":"{\"mapIntv\":5,...}"}}` (`setting` is a JSON *string*) |
| commonconfig / consume json / modelalias | `{"errno":0,"errmsg":"success","data":{}}` is sufficient as far as observed |

`pushKey[:16]` is the AES-CBC key for push frames on the TCP channel, so the
locally generated pushKey must be stable across restarts (persisted) and known
to the bridge/EchoServer.

### 1.2 TCP channel (EchoServer in cn360-proxy)
- Robot sends a type `0x0002` login; with no upstream it must be answered with
  `0x0005 0x0006 id:<product>\nr:0`.
- `0x0000` keepalives must be answered with `0x0001` when no cloud socket exists.
- Robot also sends a `21006` heartbeat (application level; can be ignored/acked).

### 1.3 Map files
- No OSS upload observed; the robot only GETs the story blob, which
  `StoryFiles.py` already serves locally.
- `changeMap` to a map that was never captured still needs 360's cloud.

### 1.4 Consumables
- `/clean/dev/resetmaterial` takes `material=<String>`; valid values unknown.
  **Not implemented** — consumable reset buttons stay baseline-only.

## 2. Fallback design (recommended)

`S8_CLOUD_MODE` env var read by the proxy addons:

- `off` (default): pure relay, today's behaviour.
- `fallback`: relay to 360; answer locally only if upstream errors or times
  out (mitmproxy `error` hook / 5xx / connection failure). The real cloud's
  answers keep priority so nothing changes while 360 is up.
- `local`: never contact 360 for the handled endpoints; answer from the addon.

Generated `pushKey`/`sid` are persisted in a JSON state file
(`S8_CLOUD_STATE`, default `/data/s8_local_cloud.json`). In `fallback` mode a
real register response from the cloud is recorded into the same state file, so
a later local answer reuses the key the robot already knows.
`S8_PROXY_IP` sets the address returned by `/list/get`.

Implementation: `proxy-patches/LocalCloud.py` (tests `test_local_cloud.py`).

## 3. Proxy wiring (in `cn360-proxy-s8.patch`, all gated on `S8_CLOUD_MODE`)

Copy `LocalCloud.py` next to `HttpHandler.py` (it is imported optionally; if
absent, behaviour is unchanged).

- `HttpHandler.request` calls `LocalCloud.request` (local mode answers early;
  the normal response handlers still run, so EchoServer picks up pushKey/sid).
- `HttpHandler.response` calls `LocalCloud.response` first (fallback replaces a
  5xx / non-JSON / endpoint-less answer; records 360's register credentials).
- New `HttpHandler.error` + `mitm.py` `error` hook: on upstream connection
  failure/timeout LocalCloud answers, then the normal response path runs.
- `_handle_ip_response` does not repoint the cloud client when the `/list/get`
  answer was ours (`X-S8-Local: 1`), otherwise it would connect to itself.
- EchoServer:
  - `local`: never connects to the cloud push server.
  - `fallback`: a failed cloud connect no longer raises; reconnect loop keeps trying.
  - `fallback`/`local`, cloud socket down: `_answer_robot_locally` parses robot
    frames, answers `0x0002` login with `0x0005 0x0006 len id:<product>\nr:0`
    and `0x0000` keepalive with `0x0005 0x0001`; data frames (incl. 21006
    heartbeat) are dropped. Local-control injection is unaffected.
  - `off`: byte-for-byte the previous behaviour.

Verified offline: patch applies to upstream `c0592b3`, all modules compile, and
a stubbed EchoServer split-feed test produced the expected login/keepalive replies.

## 4. Needs live testing
- Robot accepts locally generated pushKey/sid and binds (`bindStatus:1`).
- `fallback` timeout path with WAN blocked (mitmproxy `error` hook fires; the
  robot's own HTTP timeout must be longer than mitmproxy's upstream timeout).
- EchoServer local login/keepalive: exact login reply framing (length field
  assumed 2-byte big-endian, as in the 0x0006 cloud handshake) and whether the
  robot needs replies to 21006 heartbeats.
- `fallback` mid-session: if the cloud reconnects after a local login, the
  cloud sees frames without a login; the robot may need a reconnect.
- Commands from the bridge while in `local` mode (frames encrypted with the
  local pushKey).
