#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
# Start the patched cn360-proxy (mitmproxy) and the S8 bridge. Persistent state in /data.
set -euo pipefail

# Paths are overridable only for tests (test_run_sh.sh).
DATA="${S8_DATA_DIR:-/data}"
LIB="${S8_LIB_DIR:-}"
ROOT_HOME="${S8_ROOT_HOME:-/root}"
mkdir -p "$DATA/proxy" "$DATA/proxy/logs" "$DATA/proxy/stories" "$DATA/mitmproxy" "$DATA/bridge"
chmod 700 "$DATA"

# mitmproxy CA (the robot must trust it) and proxy files live in /data so they survive updates.
if [ ! -L "$ROOT_HOME/.mitmproxy" ]; then rm -rf "$ROOT_HOME/.mitmproxy"; ln -s "$DATA/mitmproxy" "$ROOT_HOME/.mitmproxy"; fi

# ---- one-time import from a standalone proxy/bridge (docs/OPERATIONS.md) -----
# Put the old files in /share/s8_local_import/ (state.sqlite3, stories/, mitmproxy/,
# pushkey.txt, product_id.txt); they are copied once, before anything starts.
IMPORT="${S8_IMPORT_DIR:-/share/s8_local_import}"
if [ -d "$IMPORT" ] && [ ! -e "$DATA/.imported" ]; then
  bashio::log.info "Importing state from ${IMPORT}"
  if [ -f "$IMPORT/state.sqlite3" ]; then cp -f "$IMPORT/state.sqlite3" "$DATA/bridge/state.sqlite3"; fi
  if [ -d "$IMPORT/stories" ]; then cp -a "$IMPORT/stories/." "$DATA/proxy/stories/"; fi
  if [ -d "$IMPORT/mitmproxy" ]; then cp -a "$IMPORT/mitmproxy/." "$DATA/mitmproxy/"; fi
  for f in pushkey.txt product_id.txt; do
    if [ -f "$IMPORT/$f" ]; then cp -f "$IMPORT/$f" "$DATA/proxy/$f"; fi
  done
  date -Is > "$DATA/.imported"
  bashio::log.info "Import done; remove ${IMPORT} when the add-on works"
fi

LOCAL_PROXY_IP="$(bashio::config 'local_proxy_ip')"
if [ -z "$LOCAL_PROXY_IP" ]; then
  LOCAL_PROXY_IP="$(ip -4 route get 1.1.1.1 | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
  bashio::log.info "local_proxy_ip not set; using ${LOCAL_PROXY_IP}"
fi
PROXY_PORT="$(bashio::config 'proxy_port')"
BRIDGE_PORT="$(bashio::config 'bridge_port')"
BRIDGE_BIND="$(bashio::config 'bridge_bind')"
LEVEL="$(bashio::config 'log_level' | tr '[:lower:]' '[:upper:]')"

# ---- bridge token ----------------------------------------------------------
# The bridge always runs with a token: bridge_token if set, otherwise a random one generated
# once and kept in /data/bridge/token. The integration gets it via Supervisor discovery.
# shellcheck source=s8-lib.sh disable=SC1091
. "$LIB/s8-lib.sh"
TOKEN_FILE="$DATA/bridge/token"
CONFIGURED_TOKEN=""
if bashio::config.has_value 'bridge_token'; then CONFIGURED_TOKEN="$(bashio::config 'bridge_token')"; fi
s8_ensure_token "$TOKEN_FILE" "$CONFIGURED_TOKEN" || bashio::exit.nok "could not create the bridge token"
unset CONFIGURED_TOKEN
export S8_TOKEN_FILE="$TOKEN_FILE" S8_BRIDGE_TOKEN_FILE="$TOKEN_FILE"
if bashio::config.has_value 'bridge_token'; then bashio::log.info "Bridge token: from bridge_token option"
else bashio::log.info "Bridge token: generated (kept in /data/bridge/token, sent to Home Assistant by discovery)"; fi

# ---- optional iptables redirect of the robot's HTTP(S) to mitmproxy ---------
# Rules (see /s8-iptables.sh, docs/ROUTING.md): REDIRECT robot TCP 80/443 to non-LAN
# destinations to PROXY_PORT, ip_forward + MASQUERADE for the robot. Removed on stop.
IPTABLES_UP=false
# shellcheck disable=SC2317  # called from traps
cleanup() {
  if [ -n "${PROXY_PID:-}" ]; then kill "$PROXY_PID" 2>/dev/null || true; fi
  if [ -n "${BRIDGE_PID:-}" ]; then kill "$BRIDGE_PID" 2>/dev/null || true; fi
  if [ "$IPTABLES_UP" = true ]; then
    IPTABLES_UP=false
    if "$LIB/s8-iptables.sh" down; then bashio::log.info "iptables redirect removed"; fi
  fi
}
trap 'cleanup; exit 0' TERM INT
trap cleanup EXIT

if bashio::config.true 'manage_iptables'; then
  ROBOT_IP=""
  bashio::config.has_value 'robot_ip' && ROBOT_IP="$(bashio::config 'robot_ip')"
  if [ -z "$ROBOT_IP" ]; then
    bashio::log.warning "manage_iptables is on but robot_ip is empty: no redirect installed."
    bashio::log.warning "Set robot_ip to enable the redirect; see the add-on Documentation."
  elif ! s8_valid_ipv4 "$ROBOT_IP"; then
    bashio::log.warning "robot_ip '${ROBOT_IP}' is not an IPv4 address: no redirect installed; see the add-on Documentation."
  else
    INTF=""; LAN_NET=""
    bashio::config.has_value 'interface' && INTF="$(bashio::config 'interface')"
    bashio::config.has_value 'lan_subnet' && LAN_NET="$(bashio::config 'lan_subnet')"
    ROBOT_IP="$ROBOT_IP" PROXY_PORT="$PROXY_PORT" INTF="$INTF" LAN_NET="$LAN_NET" \
      "$LIB/s8-iptables.sh" up || bashio::exit.nok "could not install iptables rules"
    IPTABLES_UP=true
    bashio::log.info "iptables redirect for ${ROBOT_IP} -> :${PROXY_PORT}"
  fi
fi

# ---- proxy ---------------------------------------------------------------
export LOCAL_PROXY_IP
export ROBOT_PORT="$(bashio::config 'robot_port')"
export LOCAL_CONTROL_HOST=127.0.0.1 LOCAL_CONTROL_PORT=4468
export BLOCK_UPDATE="$(bashio::config 'block_update')"
export CACHE_STATIC=false
export DATA_PATH="$DATA/proxy" LOG_PATH="$DATA/proxy/logs" STORY_DIR="$DATA/proxy/stories"
export MAP_INTV= PATH_INTV= STATUS_INTV=   # keep the robot's/cloud's own intervals
for l in CRYPTO ECHO HTTP MITM PACKET ROBOTSOCKETSERVER LOCALCONTROLSOCKETSERVER CLOUDSOCKET; do
  export "LOG_LEVEL_$l=$LEVEL"
done
# proxy addons (proxy-patches/*.py)
export S8_BRIDGE_URL="http://127.0.0.1:${BRIDGE_PORT}"
export AREA_SETTING_MODE="$(bashio::config 'area_setting_mode')"
export S8_FORCE_PLAIN_PUSH="$(bashio::config.true 'force_plain_push' && echo true || echo false)"
export S8_CLOUD_MODE="$(bashio::config 'cloud_mode')"
export S8_CLOUD_STATE="$DATA/proxy/s8_local_cloud.json"

# pushkey.txt / product_id.txt / update.json are read and written in the cwd.
cd "$DATA/proxy"
bashio::log.info "Starting cn360-proxy on :${PROXY_PORT} (robot push ${LOCAL_PROXY_IP}:${ROBOT_PORT})"
mitmdump --mode transparent --listen-port "$PROXY_PORT" \
  --scripts /opt/cn360-proxy/python/mitm.py \
  --scripts /opt/cn360-proxy/python/s8_addons.py \
  --set confdir="$ROOT_HOME/.mitmproxy" --quiet &
PROXY_PID=$!

# ---- bridge --------------------------------------------------------------
b() { bashio::config.true "$1" && echo true || echo false; }
export S8_STATE="$DATA/bridge/state.sqlite3"
export S8_STORY_DIR="$STORY_DIR"
export S8_BIND="$BRIDGE_BIND" S8_PORT="$BRIDGE_PORT"
export S8_PROXY=127.0.0.1
export S8_ENABLE_COMMANDS="$(b enable_commands)"
export S8_ENABLE_UNVERIFIED="$(b enable_unverified)"
export S8_ENABLE_MAP_RESTORE="$(b enable_map_restore)"
export S8_AUTO_RESTORE_PINNED="$(b auto_restore_pinned)"
export S8_ROOMS_LOCAL="$(b rooms_local)"
export S8_STATUS_POLL="$(bashio::config 'status_poll')"
export S8_PATH_POLL="$(bashio::config 'path_poll')"
export S8_WAKE_METHOD="$(bashio::config 'wake_method')"
export S8_SCHEDULE_WRITE_DORMANT="$(b schedule_write_dormant)"

cd "${S8_BRIDGE_DIR:-/opt/s8-bridge}"
bashio::log.info "Starting S8 bridge on ${BRIDGE_BIND}:${BRIDGE_PORT}"
python3 s8_bridge.py &
BRIDGE_PID=$!

# ---- Supervisor discovery: lets Home Assistant offer the integration with host/port/token
# filled in. HA Core runs with host networking (like this add-on), so loopback reaches the
# bridge. Failures only log a warning; the integration can still be added by hand.
publish_discovery() {
  local host payload
  host="$(s8_discovery_host "$BRIDGE_BIND")"
  for _ in $(seq 1 30); do
    kill -0 "$BRIDGE_PID" 2>/dev/null || return 1
    if curl -fsS -o /dev/null -m 3 -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
        "http://${host}:${BRIDGE_PORT}/api/status" 2>/dev/null; then
      payload="$(s8_discovery_payload "$host" "$BRIDGE_PORT" "$TOKEN_FILE")"
      if bashio::discovery "s8_local" "$payload" >/dev/null; then
        bashio::log.info "Sent Home Assistant discovery (bridge ${host}:${BRIDGE_PORT})"
        return 0
      fi
      break
    fi
    sleep 1
  done
  bashio::log.warning "Could not send Home Assistant discovery; add the integration manually (see Documentation)"
}
publish_discovery || true

# Exit (and let the supervisor restart us) when either process dies; the EXIT trap stops
# the other one and removes the iptables rules.
rc=0
wait -n "$PROXY_PID" "$BRIDGE_PID" || rc=$?
bashio::log.error "a service exited (rc=${rc}); stopping add-on"
exit "$rc"
