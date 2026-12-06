#!/bin/bash
# Lean replacement for cn360-proxy's start.sh: mitmdump instead of mitmweb.
#
# mitmweb keeps every flow (requests, responses, bodies, TCP messages) in memory for its UI
# until the process exits; that grows without bound and holds the robot's tokens and push
# keys. mitmdump has no flow view: each flow is dropped once the addon hooks have run.
# The S8 addons (mitm.py -> HttpHandler, StoryFiles, AreaSetting, EchoServer) only use
# per-flow hooks (server_connect, tcp_start, request, response, error) and never the UI,
# the flow list or saved flows, so they behave the same here.
#
#   flow_detail=0     don't print flows to stdout/docker logs (they contain secrets)
#   no -w/--save      nothing is written to disk
#   termlog_verbosity=warn   keep mitmproxy's own log quiet; addon logs still go to
#                    /root/logs/360proxy.log (rotating, see mitm.py)
# Extra mitmdump options can be appended via MITM_EXTRA_ARGS.
set -euo pipefail
echo "Starting (mitmdump)..."
mkdir -p /root/logs
# shellcheck disable=SC2086
PYTHONUNBUFFERED=1 exec mitmdump \
     --mode transparent \
     --listen-port "${MITM_LISTEN_PORT:-8080}" \
     --scripts /root/python/mitm.py \
     --set flow_detail=0 \
     --set termlog_verbosity="${MITM_TERMLOG:-warn}" \
     ${MITM_EXTRA_ARGS:-}
