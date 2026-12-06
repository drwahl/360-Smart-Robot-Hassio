# Operations

How to run the S8 proxy + bridge in production: deploy, health checks, watchdog,
fail-open, logs and cleanup. Paths below assume the repo's `deploy/` directory is
installed at `/opt/s8/deploy` and the proxy checkout (upstream cn360-proxy + `proxy-patches/`)
lives in `<proxy-dir>`. Replace `<...>` placeholders with your own values.

## Topology and the failure we guard against

The robot is policy-routed by a firewall (pfSense) rule to a gateway that points at the
proxy host. pfSense only skips that route when the gateway is *down*, and by default it
decides that by pinging the proxy host. If the host is up but the proxy process is dead
(or wedged), pings still succeed, the robot keeps being routed into a dead proxy and loses
the cloud. The pieces below detect that, restart the proxy, and optionally make the
gateway look down so the robot fails open to the Internet.

## Deploy

1. Build the proxy (once per upstream / patch change):
   ```sh
   git clone https://github.com/cavefire/cn360-proxy <proxy-dir>
   cd <proxy-dir> && git checkout c0592b352579eb74b1e19d8b76320aae8881d0c4
   git apply /path/to/repo/proxy-patches/cn360-proxy-s8.patch
   cp /path/to/repo/proxy-patches/AreaSetting.py python/   # optional; wire it as its docstring says
   ```
2. Install the deploy files:
   ```sh
   sudo install -d /opt/s8/deploy
   sudo cp -r /path/to/repo/deploy/. /opt/s8/deploy/
   ```
3. Start the proxy with the health check and the lean mitmdump runner:
   ```sh
   cd <proxy-dir>
   docker compose -f docker-compose.yml -f docker-compose.override.yml \
                  -f /opt/s8/deploy/docker-compose.health.yml \
                  -f /opt/s8/deploy/docker-compose.mitmdump.yml up -d --build
   docker inspect --format '{{.State.Health.Status}}' s8-proxy   # healthy after ~1 min
   ```
4. Deploy the bridge (`bridge/*.py`, `error_codes.json`) and restart its service
   (`systemctl restart s8-local`). Check `curl -s http://<bridge-ip>:8787/api/health`.
5. Install the watchdog:
   ```sh
   sudo cp /opt/s8/deploy/systemd/s8-watchdog.{service,timer} /etc/systemd/system/
   sudo cp /opt/s8/deploy/systemd/s8-watchdog.env.example /etc/default/s8-watchdog  # edit
   sudo systemctl daemon-reload && sudo systemctl enable --now s8-watchdog.timer
   S8_WD_DRY_RUN=1 sudo -E /opt/s8/deploy/s8-watchdog.sh   # one manual dry run
   ```

Rollback: drop the extra `-f` files and `docker compose ... up -d`;
`systemctl disable --now s8-watchdog.timer`.

## Health

`deploy/s8_health.py` (stdlib only; host or container):

| Check | How | Exit |
|---|---|---|
| Proxy | ports in `S8_HEALTH_PORTS` (default `8080 80 4468`: mitmproxy, robot port, local-control port) are LISTENing, read from `/proc/net/tcp*` | 1 if not |
| Bridge | `GET $S8_BRIDGE_URL/api/health` returns `{"ok": true}`; `--require-stream` also requires `proxy_stream: true` (bridge connected to port 4468) | 2 if not |

The proxy check deliberately never *connects*: a connection to port 80 is treated by
the proxy as the robot connecting (it dials the cloud and tears it down again), and one
to 4468 registers a local-control client. Options: `--proxy-only`, `-q`.

The bridge's `/api/health` needs no token and returns only booleans
(`ok`, `proxy_stream`, `robot_connected`). `robot_connected` is informational: a dormant
robot is not a proxy failure, so nothing restarts on it.

Docker health: `docker-compose.health.yml` adds a `healthcheck` (30 s interval, 3 retries)
and `restart: unless-stopped`. Docker only marks the container `unhealthy`; it does not
restart it. A crashed mitmproxy exits the container and `restart:` brings it back; a hung
one is handled by the watchdog.

## Watchdog

`s8-watchdog.timer` runs `s8-watchdog.sh` every 30 s (root). Each run:

1. `s8_health.py --proxy-only`. On success: reset the failure counter, remove fail-open.
2. On failure: increment the counter (`/run/s8-watchdog/fails`), enable fail-open if
   configured, and after `S8_WD_FAILS` (3) consecutive failures `docker restart s8-proxy`,
   at most once per `S8_WD_RESTART_GAP` (300 s).
3. Logs bridge health for information only (systemd `Restart=always` owns the bridge).

Logs: `journalctl -u s8-watchdog --since today`. Test without side effects:
`S8_WD_DRY_RUN=1`.

## Fail-open (pfSense; documentation only — the watchdog never touches pfSense)

Goal: pfSense marks the proxy gateway down whenever the *proxy* is unhealthy, not only
when the host is unreachable, so the policy-route rule is skipped and the robot goes
straight to the Internet (360 cloud works; local control is lost until the proxy is back).

Option A — health-gated ICMP (supported by `s8-watchdog.sh`):
- pfSense: *System > Routing > Gateways > <proxy gateway>*: keep *Monitor IP* = the
  proxy host (or set it explicitly). Leave gateway monitoring enabled.
- pfSense: *System > Advanced > Miscellaneous*: enable **Skip rules when gateway is
  down**, and (recommended) **State Killing on Gateway Failure** so the robot's existing
  connections to the dead proxy are dropped instead of lingering.
- Proxy host: set `S8_FAILOPEN_MONITOR_SRC=<pfSense LAN IP>` in `/etc/default/s8-watchdog`.
  While the proxy is unhealthy the watchdog inserts
  `iptables -I INPUT -s <pfSense LAN IP> -p icmp --icmp-type echo-request -m comment --comment s8-failopen -j DROP`;
  dpinger sees loss and marks the gateway down (after its loss/latency thresholds, by
  default ~10–20 s). The rule is removed on the first healthy check.
- Check: `sudo iptables -S INPUT | grep s8-failopen` (absent when healthy).

Option B — dedicated monitor IP: add a secondary address `<monitor-ip>` on the proxy
host, set it as the gateway's *Monitor IP*, and have the watchdog (or a small hook) add the
address only while healthy (`ip addr add/del <monitor-ip>/32 dev <if>`). Same effect,
without touching ICMP rules for the host's main address.

Caveats: the gateway also goes down when the whole host is down (desired). Flapping is
damped by `S8_WD_FAILS`; if needed raise dpinger's *Down* threshold too. Remember the
host-side NAT redirect (`s8-proxy-redirect.service`) only matters while pfSense routes
the robot to the host.

## Flow retention (mitmweb vs mitmdump)

Upstream `start.sh` runs `mitmweb`, which keeps every flow (bodies, tokens, push keys) in
memory for its UI until restart. `docker-compose.mitmdump.yml` replaces the command with
`deploy/start-mitmdump.sh`: `mitmdump --set flow_detail=0`, no `-w`, so flows are dropped
after the addon hooks run and nothing is printed or saved. The S8 addons (`mitm.py`,
`HttpHandler`, `StoryFiles.py`, `AreaSetting.py`, `EchoServer`) use only per-flow hooks
(`server_connect`, `tcp_start`, `request`, `response`, `error`) and never the web UI or
flow store. For debugging, temporarily drop the override to get mitmweb back (bound to
127.0.0.1:8081; reach it with `ssh -L 8081:127.0.0.1:8081 <proxy-host>`).

## Log rotation

- Proxy addon log `<proxy-dir>/logs/360proxy.log`: rotated in-process (10 MB × 10, see
  the `mitm.py` patch).
- Container stdout: capped by `docker-compose.mitmdump.yml` (`json-file`, 10 MB × 3).
  Without that override, set it in `/etc/docker/daemon.json`
  (`{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}`).
- Bridge and watchdog log to journald; cap with `SystemMaxUse=` in
  `/etc/systemd/journald.conf` if needed.
- Story files (`<proxy-dir>/data/stories`) are map data, not logs; keep them.

## Cleanup of `*.pre-*` backups

Once the deployment has been stable for a while, remove the hand-made backups on the
proxy host. Review first, then delete (stop the bridge before touching its state dir):

```sh
# review
ls -la <proxy-dir>/python/*.pre-* <bridge-dir>/state.sqlite3.pre-*
# optional: archive off-host first
tar czf ~/s8-pre-backups-$(date +%F).tgz <proxy-dir>/python/*.pre-* <bridge-dir>/state.sqlite3.pre-*
# delete
rm -i <proxy-dir>/python/*.pre-*
rm -i <bridge-dir>/state.sqlite3.pre-*
```

The `.pre-*` copies inside the image (`/root/python/*.pre-*`) disappear on the next
`docker compose build`, since they are copied from `<proxy-dir>/python`.

## Cut over from a standalone proxy host

Moves the robot from a standalone proxy host (the setup above) to the Home Assistant
add-on. Router steps (pfSense and others) are in [ROUTING.md](ROUTING.md); this section
only covers the order and the checks. Placeholders: `<robot IP>`, `<HA host>`,
`<old proxy host>`, `<proxy-dir>`.

1. **Install the dev add-on with commands off.** Add the repository, install
   *360 S8 Local (dev)*, turn `enable_commands` and `manage_iptables` off for the
   cutover (both default to on) and keep `enable_unverified` off. Use the same feature
   flags as the old host (`area_setting_mode`, `force_plain_push`, `cloud_mode`, ...).
   Start it.
2. **Check ports on the HA host** (*Terminal & SSH* add-on, or the add-on log): the proxy
   on `proxy_port` (8080), the push port `robot_port` (80), local control 4468 and the
   bridge on 8787 must be listening and not taken by another add-on:
   `ss -ltnp | grep -E ':(80|8080|4468|8787) '`. Fix conflicts before continuing.
3. **Carry over state (optional).** With the add-on stopped, put the old host's files in
   `/share/s8_local_import/` on the HA host (Samba share or *Terminal & SSH*):
   `state.sqlite3` (bridge), `stories/` (captured map files), `mitmproxy/` (the CA,
   from the proxy's `certs/`), `pushkey.txt`, `product_id.txt`. On the next start the
   add-on copies them into `/data` once (marker `/data/.imported`) and logs
   `Import done`; then delete `/share/s8_local_import/`. Without the old CA the robot
   must trust the add-on's new one (see upstream cn360-proxy).
4. **Enable the redirect.** Set `robot_ip: <robot IP>` and `manage_iptables: true`, restart
   the add-on. The log must show `iptables redirect for <robot IP> -> :8080`. Nothing
   changes for the robot yet: the router still sends it to `<old proxy host>`.
5. **Switch the router.** Change the policy route's gateway from `<old proxy host>` to
   `<HA host>` and reset the robot's states ([ROUTING.md](ROUTING.md), "Moving from
   another proxy host").
6. **Stop the old proxy, keep it installed** as a fallback:
   `cd <proxy-dir> && docker compose stop` and `systemctl disable --now s8-watchdog.timer`
   (and the old bridge `systemctl stop s8-local`). Don't remove anything yet.
7. **Verify.** Add-on log: `/list/get`, the robot's push login; the bridge's
   `/api/health` reports `proxy_stream: true` and `robot_connected: true` after the robot
   reconnects (power-cycle it if needed); the 360 app still works. The add-on's discovery
   takes over the existing integration entry and points it at `127.0.0.1`. **Remove any
   `s8_local:` block from `configuration.yaml`** (and its `!secret`): it still points at the
   old host and is ignored once the discovered entry exists.
8. Only after a few days without problems: enable commands on the add-on, switch from the
   dev to the stable add-on if desired, and decommission the old host.
9. **Dashboard and automations.** Add the generated dashboard (*Settings → Dashboards → Add
   dashboard → Community dashboards → 360 S8 robot vacuum*) or replace a hand-made one, and
   import the blueprints ([README → Blueprints](../README.md#blueprints)) to replace
   hand-written problem / consumable / offline notifications.

Rollback (any step): set the router's gateway back to `<old proxy host>`, reset the
robot's states, start the old proxy (`docker compose start`, watchdog timer, bridge),
and stop the add-on (its iptables rules are removed when it stops). If the router can't
be changed quickly, setting the rule's gateway to `default` makes the robot talk to 360
directly.
