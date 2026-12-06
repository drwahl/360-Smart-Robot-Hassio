#!/bin/bash
# Build a patched cn360-proxy tree: clone upstream at the pinned commit, apply
# proxy-patches/cn360-proxy-s8.patch and copy the proxy addon modules
# (proxy-patches/*.py, excluding test_*.py) into <target>/python/.
#
# Usage: scripts/apply-proxy-patches.sh <target-dir>
# Env:   CN360_PROXY_REPO (default upstream GitHub), CN360_PROXY_COMMIT (pinned).
#        CN360_PROXY_SRC: use an existing local checkout instead of cloning.
set -euo pipefail

REPO="${CN360_PROXY_REPO:-https://github.com/cavefire/cn360-proxy}"
COMMIT="${CN360_PROXY_COMMIT:-c0592b352579eb74b1e19d8b76320aae8881d0c4}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PATCHES="${PATCH_DIR:-$HERE/proxy-patches}"
TARGET="${1:?usage: $0 <target-dir>}"

if [ -e "$TARGET" ] && [ -n "$(ls -A "$TARGET" 2>/dev/null)" ]; then
  echo "error: $TARGET exists and is not empty" >&2; exit 1
fi

if [ -n "${CN360_PROXY_SRC:-}" ]; then
  git clone -q "$CN360_PROXY_SRC" "$TARGET"
else
  git clone -q "$REPO" "$TARGET"
fi
git -C "$TARGET" -c advice.detachedHead=false checkout -q "$COMMIT"

git -C "$TARGET" apply --whitespace=nowarn "$PATCHES/cn360-proxy-s8.patch"

: > "$TARGET/python/S8_ADDONS.txt"
for f in "$PATCHES"/*.py; do
  [ -e "$f" ] || continue
  case "$(basename "$f")" in test_*) continue ;; esac
  cp "$f" "$TARGET/python/"
  basename "$f" .py >> "$TARGET/python/S8_ADDONS.txt"
  echo "addon: $(basename "$f")"
done

# Generic hook loader: calls request/response/error of every addon listed in
# S8_ADDONS.txt that HttpHandler.py doesn't already call (e.g. AreaSetting).
cp "$HERE/scripts/s8_addons.py" "$TARGET/python/s8_addons.py"
if ! grep -q s8_addons.py "$TARGET/start.sh"; then
  sed -i 's#--scripts /root/python/mitm.py \\#--scripts /root/python/mitm.py \\\n     --scripts /root/python/s8_addons.py \\#' "$TARGET/start.sh"
fi
grep -q s8_addons.py "$TARGET/start.sh" || { echo "error: could not wire s8_addons.py into start.sh" >&2; exit 1; }

echo "patched cn360-proxy ($COMMIT) in $TARGET"
