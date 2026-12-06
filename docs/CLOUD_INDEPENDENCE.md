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

## 3. EchoServer local login/keepalive (step 3)

Not yet patched into `cn360-proxy-s8.patch`: changing the TCP framing code
without a live robot to verify is risky. Plan: in EchoServer, when
`S8_CLOUD_MODE != off` and the upstream socket is absent/failed, answer `0x0002`
with the login reply above and `0x0000` with `0x0001`. Needs a live test.

## 4. Needs live testing
- Robot accepts locally generated pushKey/sid and binds (`bindStatus:1`).
- `fallback` timeout path with WAN blocked.
- EchoServer local login/keepalive (once implemented).
