#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
# Start the patched cn360-proxy (mitmproxy) and the S8 bridge. Persistent state in /data.
set -euo pipefail

DATA=/data
mkdir -p "$DATA/proxy" "$DATA/proxy/logs" "$DATA/proxy/stories" "$DATA/mitmproxy" "$DATA/bridge"
chmod 700 "$DATA"

# mitmproxy CA (the robot must trust it) and proxy files live in /data so they survive updates.
if [ ! -L /root/.mitmproxy ]; then rm -rf /root/.mitmproxy; ln -s "$DATA/mitmproxy" /root/.mitmproxy; fi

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
TOKEN_FILE="$DATA/bridge/token"
if bashio::config.has_value 'bridge_token'; then
  printf '%s' "$(bashio::config 'bridge_token')" > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
  export S8_TOKEN_FILE="$TOKEN_FILE" S8_BRIDGE_TOKEN_FILE="$TOKEN_FILE"
else
  rm -f "$TOKEN_FILE"
  case "$BRIDGE_BIND" in 127.0.0.1|::1) ;;
    *) bashio::exit.nok "bridge_token is required when bridge_bind is not loopback" ;; esac
  bashio::log.info "No bridge_token: bridge accepts loopback clients only (any token works in the integration)."
fi

# ---- optional iptables redirect of the robot's HTTP(S) to mitmproxy ---------
if bashio::config.true 'manage_iptables'; then
  ROBOT_IP="$(bashio::config 'robot_ip')"
  INTF="$(bashio::config 'interface')"
  [ -n "$ROBOT_IP" ] || bashio::exit.nok "manage_iptables needs robot_ip"
  [ -n "$INTF" ] || INTF="$(ip -4 route get 1.1.1.1 | sed -n 's/.* dev \([^ ]*\).*/\1/p')"
  sysctl -w net.ipv4.ip_forward=1 >/dev/null 2>&1 || bashio::log.warning "could not enable ip_forward"
  for rule in \
    "POSTROUTING -s $ROBOT_IP -o $INTF -j MASQUERADE" \
    "PREROUTING -s $ROBOT_IP -p tcp --dport 80 -j REDIRECT --to-port $PROXY_PORT" \
    "PREROUTING -s $ROBOT_IP -p tcp --dport 443 -j REDIRECT --to-port $PROXY_PORT"; do
    # shellcheck disable=SC2086
    iptables -t nat -C $rule 2>/dev/null || iptables -t nat -A $rule
  done
  bashio::log.info "iptables redirect for ${ROBOT_IP} -> :${PROXY_PORT} on ${INTF}"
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

# pushkey.txt / product_id.txt / update.json are read and written in the cwd.
cd "$DATA/proxy"
bashio::log.info "Starting cn360-proxy on :${PROXY_PORT} (robot push ${LOCAL_PROXY_IP}:${ROBOT_PORT})"
mitmdump --mode transparent --listen-port "$PROXY_PORT" \
  --scripts /opt/cn360-proxy/python/mitm.py \
  --scripts /opt/cn360-proxy/python/s8_addons.py \
  --set confdir=/root/.mitmproxy --quiet &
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

cd /opt/s8-bridge
bashio::log.info "Starting S8 bridge on ${BRIDGE_BIND}:${BRIDGE_PORT}"
python3 s8_bridge.py &
BRIDGE_PID=$!

trap 'kill $PROXY_PID $BRIDGE_PID 2>/dev/null' TERM INT
# Exit (and let the supervisor restart us) when either process dies.
wait -n "$PROXY_PID" "$BRIDGE_PID"
rc=$?
bashio::log.error "a service exited (rc=${rc}); stopping add-on"
kill "$PROXY_PID" "$BRIDGE_PID" 2>/dev/null || true
exit "$rc"
