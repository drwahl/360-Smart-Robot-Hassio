#!/bin/bash
# Cut a stable release: bump the version, merge main into stable, tag vX.Y.Z.
#
# Usage: scripts/release.sh X.Y.Z [--push]
#
# 1. On main: set `version` in addon/s8_local/config.yaml and
#    custom_components/s8_local/manifest.json to X.Y.Z, re-sync the dev add-on, run the
#    tests, commit "Release X.Y.Z".
# 2. Merge main into stable (--no-ff; creates `stable` from main if it doesn't exist).
# 3. Tag vX.Y.Z (annotated) on stable.
# 4. Only with --push: push main, stable and the tag. The tag push triggers
#    .github/workflows/build.yml, which builds the stable images and creates the GitHub
#    release (HACS uses it) only if the integration's manifest version equals the tag,
#    i.e. custom_components/ or hacs.json changed since the last integration release,
#    so add-on-only releases don't make HA ask for a restart.
#    Without --push nothing leaves this machine.
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION="${1:-}"; PUSH=false
[ "${2:-}" = --push ] && PUSH=true
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "usage: $0 X.Y.Z [--push]" >&2; exit 2; }
TAG="v$VERSION"

[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || { echo "error: run on main" >&2; exit 1; }
if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "error: working tree has changes" >&2; exit 1
fi
git rev-parse -q --verify "refs/tags/$TAG" >/dev/null && { echo "error: tag $TAG exists" >&2; exit 1; }

current="$(sed -n -E 's/^version: *"?([^"]*)"?.*/\1/p' addon/s8_local/config.yaml)"
newest="$(printf '%s\n%s\n' "$current" "$VERSION" | sort -V | tail -1)"
if [ "$VERSION" = "$current" ] || [ "$newest" != "$VERSION" ]; then
  echo "error: $VERSION must be greater than the current $current" >&2; exit 1
fi

sed -i -E "s/^version: .*/version: \"$VERSION\"/" addon/s8_local/config.yaml
# The integration's version (and with it a GitHub release / HACS update, which needs an HA
# restart) only moves when the integration changed since its last release: the last vX.Y.Z
# tag whose manifest.json version equals the tag.
last_int=""
for t in $(git tag -l 'v[0-9]*' --sort=-v:refname); do
  if git show "$t:custom_components/s8_local/manifest.json" 2>/dev/null | grep -q "\"version\": *\"${t#v}\""; then
    last_int="$t"; break
  fi
done
if [ -z "$last_int" ] || ! git diff --quiet "$last_int" HEAD -- custom_components hacs.json; then
  sed -i -E "s/(\"version\": *)\"[^\"]*\"/\1\"$VERSION\"/" custom_components/s8_local/manifest.json
  echo "integration changed since ${last_int:-the start}: manifest version -> $VERSION (GitHub release)"
else
  echo "integration unchanged since $last_int: add-on only release (no GitHub release)"
fi
python3 scripts/sync_dev_addon.py >/dev/null
if [ -z "${S8_RELEASE_SKIP_TESTS:-}" ]; then
  ./run_tests.sh | tail -1 | grep -qx ALL-TESTS-RAN || { echo "error: tests failed" >&2; exit 1; }
fi
git add addon/s8_local/config.yaml custom_components/s8_local/manifest.json addon/s8_local_dev
git commit -qm "Release $VERSION"

if git rev-parse -q --verify refs/heads/stable >/dev/null; then
  git checkout -q stable
  git merge -q --no-ff main -m "Merge main into stable for $VERSION"
else
  git checkout -q -b stable
fi
git tag -a "$TAG" -m "360 S8 Local $VERSION"
git checkout -q main
echo "Release $VERSION committed on main, merged into stable, tagged $TAG."

if [ "$PUSH" = true ]; then
  git push origin main stable "$TAG"
else
  echo "Not pushed. To publish: git push origin main stable $TAG"
fi
