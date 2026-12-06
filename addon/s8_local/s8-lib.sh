# shellcheck shell=bash
# Pure helpers for run.sh (sourced; no bashio). Tested by test_s8_lib.sh.

# s8_valid_ipv4 ADDR: exit 0 if ADDR is a dotted-quad IPv4 address (each octet 0-255).
s8_valid_ipv4() {
  local ip="${1:-}" o
  local -a parts
  [[ "$ip" =~ ^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$ ]] || return 1
  IFS=. read -r -a parts <<< "$ip"
  for o in "${parts[@]}"; do
    [ "$((10#$o))" -le 255 ] || return 1
  done
}

# s8_ensure_token FILE [CONFIGURED]: make FILE hold the bridge token (mode 600).
# CONFIGURED non-empty -> written to FILE. Empty -> keep FILE if it already holds a token,
# otherwise generate a random one once. Never prints the token.
s8_ensure_token() {
  local file="$1" configured="${2:-}"
  umask 077
  if [ -n "$configured" ]; then
    printf '%s' "$configured" > "$file"
  elif [ ! -s "$file" ]; then
    head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$file"
  fi
  chmod 600 "$file"
  [ -s "$file" ]
}

# s8_discovery_host BIND: address Home Assistant Core should use for the bridge.
# Core runs with host networking on HAOS/Supervised, like this add-on, so loopback works;
# wildcard binds are reached via loopback too.
s8_discovery_host() {
  case "${1:-}" in
    ''|0.0.0.0|127.0.0.1|::|::1|localhost) echo 127.0.0.1 ;;
    *) echo "$1" ;;
  esac
}

# s8_discovery_payload HOST PORT TOKENFILE: JSON config for the Supervisor discovery message.
s8_discovery_payload() {
  python3 -c 'import json,sys; print(json.dumps({"host": sys.argv[1], "port": int(sys.argv[2]),
"token": open(sys.argv[3]).read().strip()}))' "$1" "$2" "$3"
}
