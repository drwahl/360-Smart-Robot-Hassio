#!/bin/bash
# S8 proxy watchdog. Run every 30 s from s8-watchdog.timer (as root: it uses docker and,
# for fail-open, iptables).
#
#  1. Runs s8_health.py --proxy-only on the host (the proxy uses network_mode: host).
#  2. After S8_WD_FAILS consecutive failures, restarts the proxy container, at most once
#     per S8_WD_RESTART_GAP seconds (so a crash loop doesn't become a restart storm).
#  3. Optional fail-open (S8_FAILOPEN_MONITOR_SRC set): while the proxy is unhealthy, drop
#     ICMP echo requests from the pfSense gateway monitor, so dpinger marks the proxy
#     gateway down and pfSense sends the robot straight to the Internet. Removed again as
#     soon as the proxy is healthy. See docs/OPERATIONS.md ("Fail-open").
#
# The bridge is reported but never restarted from here (systemd Restart=always owns it).
# Nothing here talks to the robot or opens the proxy's robot/control ports.
#
# Config (environment, e.g. /etc/default/s8-watchdog):
#   S8_PROXY_CONTAINER        container name                 (default s8-proxy)
#   S8_HEALTH                 path to s8_health.py           (default: next to this script)
#   S8_WD_FAILS               failures before restart        (default 3)
#   S8_WD_RESTART_GAP         min seconds between restarts   (default 300)
#   S8_WD_STATE               state directory                (default /run/s8-watchdog)
#   S8_FAILOPEN_MONITOR_SRC   pfSense source IP of gateway-monitor pings (empty = off)
#   S8_WD_DRY_RUN=1           log actions instead of doing them
set -u

CONTAINER=${S8_PROXY_CONTAINER:-s8-proxy}
HEALTH=${S8_HEALTH:-$(dirname "$(readlink -f "$0")")/s8_health.py}
FAILS=${S8_WD_FAILS:-3}
GAP=${S8_WD_RESTART_GAP:-300}
STATE=${S8_WD_STATE:-/run/s8-watchdog}
MONITOR=${S8_FAILOPEN_MONITOR_SRC:-}
DRY=${S8_WD_DRY_RUN:-0}
TAG=s8-failopen

log() { echo "s8-watchdog: $*"; }
run() { if [ "$DRY" = 1 ]; then log "DRY-RUN: $*"; else "$@"; fi; }

failopen_rule() { iptables "$1" INPUT -s "$MONITOR" -p icmp --icmp-type echo-request -m comment --comment "$TAG" -j DROP; }
failopen_on() {
    [ -n "$MONITOR" ] || return 0
    failopen_rule -C 2>/dev/null && return 0
    log "proxy unhealthy: fail-open ON (dropping gateway-monitor pings from $MONITOR)"
    run failopen_rule -I
}
failopen_off() {
    [ -n "$MONITOR" ] || return 0
    while failopen_rule -C 2>/dev/null; do
        log "proxy healthy: fail-open OFF"
        run failopen_rule -D || break
        [ "$DRY" = 1 ] && break
    done
}

mkdir -p "$STATE"
count=$(cat "$STATE/fails" 2>/dev/null || echo 0)
last=$(cat "$STATE/last_restart" 2>/dev/null || echo 0)
now=$(date +%s)

if python3 "$HEALTH" --proxy-only -q; then
    [ "$count" -gt 0 ] && log "proxy healthy again after $count failed check(s)"
    echo 0 > "$STATE/fails"
    failopen_off
else
    count=$((count + 1)); echo "$count" > "$STATE/fails"
    log "proxy check failed ($count/$FAILS): $(python3 "$HEALTH" --proxy-only 2>&1)"
    failopen_on
    if [ "$count" -ge "$FAILS" ]; then
        if [ $((now - last)) -ge "$GAP" ]; then
            log "restarting container $CONTAINER"
            run docker restart "$CONTAINER" && echo "$now" > "$STATE/last_restart"
        else
            log "restart suppressed (last restart $((now - last)) s ago, gap $GAP s)"
        fi
    fi
fi

# Informational only: bridge state (exit 2 = bridge unhealthy).
python3 "$HEALTH" -q; rc=$?
[ "$rc" -eq 2 ] && log "bridge unhealthy: $(python3 "$HEALTH" 2>&1 | tail -1)"
exit 0
