# Publish audit (private data)

Scope: working tree of branch `agents-audit` and full history (`git log --all -p`, 30 commits,
all refs incl. `packaging`). Scan date 2026-12-06. Values are not repeated here; refer to
file:line / commit.

Searched for: RFC1918 IPv4 (10/8, 172.16/12, 192.168/16), host/domain names (deployment host,
personal domain, HA hostname), `/home/` paths, usernames, emails/phones, tokens / push keys /
signed URLs / private keys / long random strings, device serials (`360TY…`, `sn=`), real map
`cleanId` timestamps, Wi-Fi SSIDs, device/room names from the real home, binary blobs.

## Summary

| # | Finding | Where (tree) | Where (history) | Status |
|---|---|---|---|---|
| 1 | Real map cleanId timestamps (3 known values) | was `bridge/test_s8_bridge.py:17,195`, `bridge/test_s8_local.py:119-133`, `bridge/test_s8_maps.py:16` | added 10154c1, 598e0a1, e3a072c | **Fixed in tree** (76d1684, → `1600000100/200/300`); **history rewrite needed** |
| 2 | Same timestamp in TODO.md | `TODO.md:57` | 598e0a1 | **Not edited (per instruction)**; needs tree edit + history rewrite |
| 3 | Deployment hostname | `TODO.md:66` (×2), `TODO.md:69`, `TODO.md:80` | 7650604, 2ec0e50; also `custom_components/s8_local/__init__.py` docstring in 1b72095 (removed in 10154c1) | TODO.md **not edited**; history rewrite needed |
| 4 | Personal device name of the robot | `TODO.md:28`, `TODO.md:55`; was `custom_components/s8_local/www/s8-map-card.js:5` | 7b5d213, 598e0a1, 8a4b15b | Card **fixed in tree** (76d1684, → generic title); TODO.md not edited; low sensitivity, rewrite optional |
| 5 | HA dashboard name + home details (room names, map age, incident dates) | `TODO.md:3,28,34,36,42` | various TODO commits | Low sensitivity; consider generalising TODO.md before publishing |
| 6 | Network topology (router brand / policy routing) | `TODO.md:66,80` | 7650604, 2ec0e50 | Low sensitivity (no addresses); optional |
| 7 | Commit author email is a corporate address | all 30 commits (author+committer) | all | Decide before publishing; fix with `git filter-repo --mailmap` |

## Checked and clean (no action)

- **IPs**: only `127.0.0.1`, `0.0.0.0`, RFC 5737 `192.0.2.10` (README), and in
  `proxy-patches/cn360-proxy-s8.patch:287,652,658,668` the upstream default `LOCAL_PROXY_IP`
  `192.168.0.254` (context lines from upstream cn360-proxy, not ours). Line 651 has a public
  360 cloud push IP — vendor infrastructure, needed for the redirect; not private.
- **Tokens / keys / secrets**: none. Only code handling them (`Bearer` header building,
  `push_key` in upstream patch context) and the fake `Signature=SECRET` in
  `bridge/test_s8_bridge.py:327`. No long random strings except git hashes and the pinned
  upstream commit in `scripts/apply-proxy-patches.sh` (branch `packaging`, 891ab4c).
  `.gitignore` already excludes token, pushkey.txt, secrets.yaml, .env, certs, logs, data,
  sqlite, png, pcap, mitm.
- **Serials**: only synthetic `SN1`, `SN-1`, `SN-2`, `360TY000000000000`; `sn=<serial>` in docs.
- **Hosts / URLs**: only github.com, 360's public cloud hosts and the public Aliyun OSS bucket
  host pattern (vendor, needed by `StoryFiles.py`). No personal domain, HA hostname, `/home/`
  path or username anywhere in tree or history. `/root/...` paths are container defaults.
- **Emails/phones/SSIDs**: none in content (only the commit metadata, #7). "wifi" only as
  the `21019` command name.
- **Binary files**: none ever committed. No deleted files carrying captures.
- Other test timestamps (`1700000000`, `1700000001`) are synthetic.

## Fixed in tree (commit 76d1684)

- `bridge/test_s8_bridge.py`, `bridge/test_s8_local.py`, `bridge/test_s8_maps.py`: the three
  real timestamps (`<TS1..3>`) → `1600000100`, `1600000200`, `1600000300` (ordering preserved, so
  "oldest first" assertions still hold). `./run_tests.sh`: 90 bridge + 1 proxy test OK,
  card tests OK.
- `custom_components/s8_local/www/s8-map-card.js:5`: example title → `Vacuum`.

## Still needed before pushing

1. Edit `TODO.md` (items #2–#6): replace the timestamp with `…<timestamp>`, the host name with
   "the proxy host", the robot/dashboard names with generic wording. Sibling branches that
   still carry the old test fixtures must be merged after 76d1684 (or re-run the sed below).
2. Rewrite history (all refs), e.g. with `git filter-repo` on a fresh clone. Create
   `replacements.txt` (one rule per line, `literal==>replacement`; `regex:` prefix for regex):

   ```text
   <TS1>==><synthetic e.g. 1600000100>
   <TS2>==><synthetic e.g. 1600000200>
   <TS3>==><synthetic e.g. 1600000300>
   regex:\b<HOSTNAME>\b==>proxy-host
   regex:\b<ROBOT_NAME>\b==>Vacuum
   ```

   Fill `<TS1..3>` from the pre-fix lines of 76d1684 (`git show 76d1684`, the `-` side),
   `<HOSTNAME>` from `TODO.md:66`, `<ROBOT_NAME>` from `TODO.md:55`. Map TS1<TS2<TS3 to
   increasing synthetic values (tests assert ordering). Then:

   ```sh
   git clone --no-local <repo> s8-publish && cd s8-publish
   git filter-repo --replace-text ../replacements.txt
   # optional, finding #7:
   printf 'Your Name <public@example.com> <corporate@address>\n' > ../mailmap
   git filter-repo --mailmap ../mailmap
   git log --all -p | grep -nE '<TS1>|<TS2>|<TS3>|<HOSTNAME>|<ROBOT_NAME>' || echo clean
   ./run_tests.sh
   ```

   Note `--replace-text` also rewrites the same strings in `TODO.md` history, so step 1 and
   step 2 together leave no trace. Verify tests still pass after the rewrite (timestamps keep
   their order).
3. Re-run this scan right before the first push.
