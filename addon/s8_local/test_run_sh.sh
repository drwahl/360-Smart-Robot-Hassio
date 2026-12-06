#!/bin/bash
# Tests for run.sh + s8-lib.sh with stubbed bashio, mitmdump, bridge, curl and iptables
# (no root, no network, no real rules). Checks token handling, robot_ip / manage_iptables
# behaviour and the Supervisor discovery message.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
fail() { echo "FAIL: $*"; echo "--- log"; cat "$T/log" 2>/dev/null || true; exit 1; }

# ---- s8-lib.sh unit checks ----------------------------------------------------
# shellcheck source=s8-lib.sh
. "$HERE/s8-lib.sh"
for ip in 192.0.2.67 0.0.0.0 255.255.255.255 10.0.0.1; do s8_valid_ipv4 "$ip" || fail "valid ip $ip"; done
for ip in '' 192.0.2 192.0.2.256 192.0.2.1.5 a.b.c.d '192.0.2.1 ' 1.2.3.04x; do
  if s8_valid_ipv4 "$ip"; then fail "invalid ip accepted: '$ip'"; fi
done
[ "$(s8_discovery_host 127.0.0.1)" = 127.0.0.1 ] || fail "discovery host loopback"
[ "$(s8_discovery_host 0.0.0.0)" = 127.0.0.1 ] || fail "discovery host wildcard"
[ "$(s8_discovery_host 192.0.2.10)" = 192.0.2.10 ] || fail "discovery host explicit"
s8_ensure_token "$T/tok" ""; t1="$(cat "$T/tok")"
[ "${#t1}" = 64 ] || fail "generated token length ${#t1}"
s8_ensure_token "$T/tok" ""; [ "$(cat "$T/tok")" = "$t1" ] || fail "token not kept"
[ "$(stat -c %a "$T/tok")" = 600 ] || fail "token mode"
s8_ensure_token "$T/tok" "configured-placeholder"; [ "$(cat "$T/tok")" = configured-placeholder ] || fail "configured token"
python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d=={"host":"127.0.0.1","port":8787,"token":"configured-placeholder"}, d' \
  "$(s8_discovery_payload 127.0.0.1 8787 "$T/tok")" || fail "discovery payload"

# ---- run.sh with stubs ------------------------------------------------------------
mkdir -p "$T/bin" "$T/lib" "$T/bridge"
cat > "$T/bin/mitmdump" <<'EOF'
#!/bin/sh
exec sleep 30
EOF
cat > "$T/bin/curl" <<'EOF'
#!/bin/sh
echo "curl $*" | sed 's/Bearer [^ ]*/Bearer XXX/' >> "$FAKE_DIR/curl.log"
exit 0
EOF
cat > "$T/bin/ip" <<'EOF'
#!/bin/sh
echo "1.1.1.1 via 192.0.2.1 dev end0 src 192.0.2.10 uid 0"
EOF
cat > "$T/lib/s8-iptables.sh" <<'EOF'
#!/bin/sh
echo "iptables $1 robot=${ROBOT_IP:-}" >> "$FAKE_DIR/ipt.log"
EOF
cp "$HERE/s8-lib.sh" "$T/lib/s8-lib.sh"
# Fake bridge: record the env it got, then exit so run.sh stops.
cat > "$T/bridge/s8_bridge.py" <<'EOF'
import os, time
with open(os.environ['FAKE_DIR'] + '/bridge.env', 'w') as f:
    for k in ('S8_TOKEN_FILE', 'S8_BIND', 'S8_PORT', 'S8_ENABLE_COMMANDS', 'S8_ENABLE_UNVERIFIED',
              'S8_ENABLE_MAP_RESTORE'):
        f.write(f'{k}={os.environ.get(k, "")}\n')
time.sleep(2)
EOF
chmod +x "$T/bin/"* "$T/lib/"*

cat > "$T/bashio.sh" <<'EOF'
# Minimal bashio: options come from $FAKE_DIR/options.json.
opt() { python3 -c 'import json,sys; v=json.load(open(sys.argv[1])).get(sys.argv[2]); print("" if v is None else (str(v).lower() if isinstance(v,bool) else v))' "$FAKE_DIR/options.json" "$1"; }
bashio::config() { opt "$1"; }
bashio::config.has_value() { [ -n "$(opt "$1")" ]; }
bashio::config.true() { [ "$(opt "$1")" = true ]; }
bashio::log.info() { echo "INFO: $*" >> "$FAKE_DIR/log"; }
bashio::log.warning() { echo "WARN: $*" >> "$FAKE_DIR/log"; }
bashio::log.error() { echo "ERROR: $*" >> "$FAKE_DIR/log"; }
bashio::exit.nok() { echo "FATAL: $*" >> "$FAKE_DIR/log"; exit 1; }
bashio::discovery() { echo "$1 $2" >> "$FAKE_DIR/discovery.log"; echo uuid; }
EOF

base_opts='{"local_proxy_ip":"","robot_port":80,"proxy_port":8080,"block_update":true,
 "bridge_bind":"127.0.0.1","bridge_port":8787,"bridge_token":"","enable_commands":true,
 "enable_unverified":false,"enable_map_restore":true,"auto_restore_pinned":false,"rooms_local":false,
 "area_setting_mode":"local","status_poll":120,"path_poll":4,"force_plain_push":true,"cloud_mode":"off",
 "wake_method":"start_pause","schedule_write_dormant":false,"manage_iptables":true,"robot_ip":"",
 "interface":"","lan_subnet":"","log_level":"info"}'

run() {  # run OPTIONS_JSON_PATCH  (python dict update applied to base_opts)
  rm -f "$T/log" "$T/discovery.log" "$T/ipt.log" "$T/curl.log" "$T/bridge.env"
  python3 -c 'import json,sys; d=json.loads(sys.argv[1]); d.update(json.loads(sys.argv[2])); json.dump(d,open(sys.argv[3],"w"))' \
    "$base_opts" "$1" "$T/options.json"
  FAKE_DIR="$T" PATH="$T/bin:$PATH" S8_DATA_DIR="$T/data" S8_LIB_DIR="$T/lib" S8_ROOT_HOME="$T/home" \
    S8_IMPORT_DIR="$T/none" S8_BRIDGE_DIR="$T/bridge" \
    bash -c ". '$T/bashio.sh'; . '$HERE/run.sh'" >/dev/null 2>&1 || true
}
mkdir -p "$T/home"

# 1. defaults: no robot_ip -> warning, no iptables, services start, token generated, discovery sent
run '{}'
grep -q "WARN: .*robot_ip is empty" "$T/log" || fail "missing robot_ip warning"
grep -q "Set robot_ip to enable the redirect" "$T/log" || fail "robot_ip hint"
[ ! -e "$T/ipt.log" ] || fail "iptables touched without robot_ip"
grep -q "FATAL" "$T/log" && fail "add-on failed without robot_ip"
grep -q "Starting S8 bridge" "$T/log" || fail "bridge not started"
tok="$(cat "$T/data/bridge/token")"
[ "${#tok}" = 64 ] || fail "token not generated"
grep -q "S8_TOKEN_FILE=$T/data/bridge/token" "$T/bridge.env" || fail "bridge not given the token"
grep -q "S8_ENABLE_COMMANDS=true" "$T/bridge.env" || fail "commands not enabled"
grep -q "S8_ENABLE_UNVERIFIED=false" "$T/bridge.env" || fail "unverified enabled"
grep -q "S8_ENABLE_MAP_RESTORE=true" "$T/bridge.env" || fail "map restore not enabled"
grep -qF "$tok" "$T/log" && fail "token printed in the log"
grep -q '^s8_local {"host": "127.0.0.1", "port": 8787, "token": "'"$tok"'"}$' "$T/discovery.log" \
  || fail "discovery message: $(cat "$T/discovery.log" 2>/dev/null)"

# 2. restart keeps the generated token
run '{}'
[ "$(cat "$T/data/bridge/token")" = "$tok" ] || fail "token changed across restarts"

# 3. robot_ip set -> redirect up, then down on exit
run '{"robot_ip":"192.0.2.67"}'
grep -qx "iptables up robot=192.0.2.67" "$T/ipt.log" || fail "iptables not installed"
grep -qx "iptables down robot=" "$T/ipt.log" || fail "iptables not removed on exit"

# 4. invalid robot_ip -> warning, no iptables, still runs
run '{"robot_ip":"192.0.2.300"}'
grep -q "WARN: robot_ip .*not an IPv4" "$T/log" || fail "invalid robot_ip warning"
[ ! -e "$T/ipt.log" ] || fail "iptables touched with invalid robot_ip"
grep -q "Starting S8 bridge" "$T/log" || fail "bridge not started (invalid ip)"

# 5. manage_iptables off -> no warning, no iptables
run '{"manage_iptables":false}'
grep -q "robot_ip" "$T/log" && fail "robot_ip warning with manage_iptables off"
[ ! -e "$T/ipt.log" ] || fail "iptables touched with manage_iptables off"

# 6. configured bridge_token wins and is announced; never logged
run '{"bridge_token":"placeholder-token-123"}'
[ "$(cat "$T/data/bridge/token")" = placeholder-token-123 ] || fail "configured token not used"
grep -q '"token": "placeholder-token-123"' "$T/discovery.log" || fail "configured token not announced"
grep -q "placeholder-token-123" "$T/log" && fail "configured token printed"

echo "run.sh tests: OK"
