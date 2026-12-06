#!/bin/bash
# Tests for s8-iptables.sh with a fake iptables / ip / sysctl (no root, no real rules).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/state"

cat > "$T/bin/fake-ipt" <<'EOF'
#!/bin/bash
# Minimal iptables: -t TABLE (-S [CHAIN] | -A CHAIN ... | -I CHAIN ... | -D CHAIN ...)
S="$FAKE_STATE"; table=filter
[ "$1" = -t ] && { table="$2"; shift 2; }
f="$S/$table"; touch "$f"
op="$1"; chain="${2:-}"; shift; [ $# -gt 0 ] && shift
rest="$*"
case "$op" in
  -S) if [ -z "$chain" ]; then cat "$f"; [ "$table" = filter ] && [ -n "${FAKE_DOCKER_USER:-}" ] && echo "-N DOCKER-USER"; exit 0
      elif [ "$chain" = DOCKER-USER ] && [ -z "${FAKE_DOCKER_USER:-}" ]; then exit 1
      else grep -- "^-A $chain " "$f" || true; fi ;;
  -A) echo "-A $chain $rest" >> "$f" ;;
  -I) { echo "-A $chain $rest"; cat "$f"; } > "$f.n" && mv "$f.n" "$f" ;;
  -D) line="-A $chain $rest"
      grep -qxF -- "$line" "$f" || { echo "no such rule: $line" >&2; exit 1; }
      grep -vxF -- "$line" "$f" > "$f.n" || true; mv "$f.n" "$f" ;;
esac
EOF
cat > "$T/bin/ip" <<'EOF'
#!/bin/bash
case "$*" in
  "-4 route get 1.1.1.1") echo "1.1.1.1 via 192.0.2.1 dev end0 src 192.0.2.10 uid 0" ;;
  "-4 route show dev end0 scope link proto kernel") echo "192.0.2.0/24 proto kernel scope link src 192.0.2.10" ;;
  *) exit 1 ;;
esac
EOF
printf '#!/bin/sh\nexit 0\n' > "$T/bin/sysctl"
chmod +x "$T/bin/"*
export PATH="$T/bin:$PATH" FAKE_STATE="$T/state" IPT=fake-ipt

fail() { echo "FAIL: $*"; echo "--- nat"; cat "$T/state/nat" 2>/dev/null; echo "--- filter"; cat "$T/state/filter" 2>/dev/null; exit 1; }
count() { grep -c -- "$1" "$T/state/$2" 2>/dev/null || true; }

S="$HERE/s8-iptables.sh"
out="$(ROBOT_IP=192.0.2.67 PROXY_PORT=8080 bash "$S" up)"
grep -qxF -- "-A PREROUTING -s 192.0.2.67 ! -d 192.0.2.0/24 -p tcp -m multiport --dports 80,443 -m comment --comment s8-local -j REDIRECT --to-ports 8080" "$T/state/nat" || fail "redirect rule"
grep -qxF -- "-A POSTROUTING -s 192.0.2.67 -o end0 -m comment --comment s8-local -j MASQUERADE" "$T/state/nat" || fail "masquerade rule"
[ "$(count 'FORWARD .*s8-local' filter)" = 2 ] || fail "forward accept rules"
case "$out" in *"LAN 192.0.2.0/24"*"forward chain FORWARD"*) ;; *) fail "summary: $out" ;; esac

# idempotent
ROBOT_IP=192.0.2.67 PROXY_PORT=8080 bash "$S" up >/dev/null
[ "$(count s8-local nat)" = 2 ] || fail "nat not idempotent"
[ "$(count s8-local filter)" = 2 ] || fail "filter not idempotent"

# overrides: lan subnet, interface, port, DOCKER-USER chain
FAKE_DOCKER_USER=1 ROBOT_IP=192.0.2.67 PROXY_PORT=18080 INTF=eth9 LAN_NET=198.51.100.0/24 bash "$S" up >/dev/null
grep -q -- "! -d 198.51.100.0/24 .*--to-ports 18080" "$T/state/nat" || fail "lan/port override"
grep -q -- "-o eth9 " "$T/state/nat" || fail "interface override"
[ "$(count 'DOCKER-USER .*s8-local' filter)" = 2 ] || fail "DOCKER-USER chain"
[ "$(count s8-local nat)" = 2 ] || fail "old rules not replaced"

# foreign rules survive down
echo "-A PREROUTING -p tcp --dport 22 -j ACCEPT" >> "$T/state/nat"
bash "$S" down
[ "$(count s8-local nat)" = 0 ] || fail "down left nat rules"
[ "$(count s8-local filter)" = 0 ] || fail "down left filter rules"
[ "$(count 'dport 22' nat)" = 1 ] || fail "down removed a foreign rule"

# missing robot ip
if bash "$S" up 2>/dev/null; then fail "up without ROBOT_IP succeeded"; fi
echo "s8-iptables tests: OK"
