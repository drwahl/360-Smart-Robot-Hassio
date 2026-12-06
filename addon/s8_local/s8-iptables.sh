#!/bin/bash
# Add / remove the add-on's NAT rules for the robot (manage_iptables). Plain bash, no bashio,
# so it is testable with a fake `iptables` (addon/s8_local/test_s8_iptables.sh).
#
# Usage: s8-iptables.sh up|down
# Env:   ROBOT_IP (required for up), PROXY_PORT (8080), INTF (default: interface of the
#        default route), LAN_NET (default: kernel route of INTF, e.g. 192.0.2.0/24),
#        IPT (iptables binary; default: auto-detect legacy/nft, whichever the host uses).
#
# up:   ip_forward=1, and in the nat/filter tables, tagged with comment "s8-local":
#         PREROUTING  -s ROBOT_IP ! -d LAN_NET -p tcp -m multiport --dports 80,443
#                     -j REDIRECT --to-ports PROXY_PORT
#         POSTROUTING -s ROBOT_IP -o INTF -j MASQUERADE        (HA host as DHCP gateway)
#         DOCKER-USER (or FORWARD) accept ROBOT_IP and replies   (Docker's FORWARD policy is DROP)
#       Any earlier s8-local rules are removed first, so it is idempotent.
# down: remove every rule tagged s8-local. ip_forward is left as is (Docker needs it).
set -euo pipefail

TAG=s8-local

pick_ipt() {
  if [ -n "${IPT:-}" ]; then echo "$IPT"; return; fi
  # Use the backend the host's Docker uses (its DOCKER chain is in the nat table).
  local b
  for b in iptables-legacy iptables-nft; do
    if command -v "$b" >/dev/null 2>&1 && "$b" -t nat -S 2>/dev/null | grep -q -- '-N DOCKER'; then
      echo "$b"; return
    fi
  done
  echo iptables
}
IPT="$(pick_ipt)"

down() {
  local table line
  for table in nat filter; do
    # Delete by turning each "-A CHAIN spec" line carrying our tag into "-D CHAIN spec".
    { "$IPT" -t "$table" -S 2>/dev/null || true; } | { grep -- "--comment $TAG" || true; } |
      while read -r line; do
        eval "\"\$IPT\" -t $table -D ${line#-A }" || true
      done
  done
}

up() {
  : "${ROBOT_IP:?ROBOT_IP is required}"
  PROXY_PORT="${PROXY_PORT:-8080}"
  if [ -z "${INTF:-}" ]; then
    INTF="$(ip -4 route get 1.1.1.1 | sed -n 's/.* dev \([^ ]*\).*/\1/p')"
  fi
  [ -n "$INTF" ] || { echo "error: could not determine interface" >&2; exit 1; }
  if [ -z "${LAN_NET:-}" ]; then
    LAN_NET="$(ip -4 route show dev "$INTF" scope link proto kernel | awk 'NR==1 {print $1}')"
  fi
  [ -n "$LAN_NET" ] || { echo "error: could not determine LAN subnet of $INTF; set lan_subnet" >&2; exit 1; }

  down
  sysctl -w net.ipv4.ip_forward=1 >/dev/null 2>&1 || echo "warning: could not enable ip_forward" >&2

  local fwd=FORWARD
  "$IPT" -t filter -S DOCKER-USER >/dev/null 2>&1 && fwd=DOCKER-USER
  "$IPT" -t nat -A PREROUTING -s "$ROBOT_IP" ! -d "$LAN_NET" -p tcp -m multiport --dports 80,443 \
    -m comment --comment "$TAG" -j REDIRECT --to-ports "$PROXY_PORT"
  "$IPT" -t nat -A POSTROUTING -s "$ROBOT_IP" -o "$INTF" -m comment --comment "$TAG" -j MASQUERADE
  "$IPT" -t filter -I "$fwd" -s "$ROBOT_IP" -m comment --comment "$TAG" -j ACCEPT
  "$IPT" -t filter -I "$fwd" -d "$ROBOT_IP" -m conntrack --ctstate RELATED,ESTABLISHED \
    -m comment --comment "$TAG" -j ACCEPT
  echo "iptables: $IPT, interface $INTF, LAN $LAN_NET, forward chain $fwd"
}

case "${1:-}" in
  up) up ;;
  down) down ;;
  *) echo "usage: $0 up|down" >&2; exit 2 ;;
esac
