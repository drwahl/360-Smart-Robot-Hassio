#!/bin/bash
# Test scripts/release.sh in a throwaway clone (no remote, nothing pushed).
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
git clone -q "$HERE" "$T/r"
cd "$T/r"
git checkout -q -B main HEAD
git remote remove origin
# Start without release tags so the "first release" path is deterministic (CI tag builds
# check out the tag being released).
git tag -l | xargs -r git tag -d >/dev/null
# Use the working tree's release.sh / helpers (they may not be committed yet).
cp "$HERE/scripts/release.sh" "$HERE/scripts/sync_dev_addon.py" scripts/
git add -A scripts && git -c user.name=t -c user.email=t@example.invalid commit -qm wip --allow-empty
export S8_RELEASE_SKIP_TESTS=1 GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid

fail() { echo "FAIL: $*"; exit 1; }
cur="$(sed -n -E 's/^version: *"?([^"]*)"?.*/\1/p' addon/s8_local/config.yaml)"
IFS=. read -r a b c <<< "$cur"; next="$a.$b.$((c + 1))"

if scripts/release.sh "$cur" >/dev/null 2>&1; then fail "same version accepted"; fi
if scripts/release.sh 1.2 >/dev/null 2>&1; then fail "bad version accepted"; fi
out="$(scripts/release.sh "$next")"
case "$out" in *"Not pushed"*) ;; *) fail "no 'Not pushed' message: $out" ;; esac
[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || fail "not back on main"
grep -q "^version: \"$next\"" addon/s8_local/config.yaml || fail "config.yaml version"
grep -q "\"version\": \"$next\"" custom_components/s8_local/manifest.json || fail "manifest version"
[ "$(git rev-parse "v$next^{commit}")" = "$(git rev-parse stable)" ] || fail "tag not on stable"
git merge-base --is-ancestor main stable || fail "main not merged into stable"
[ "$(git show stable:addon/s8_local/config.yaml | sed -n -E 's/^version: *"?([^"]*)"?.*/\1/p')" = "$next" ] || fail "stable version"
if scripts/release.sh "$next" >/dev/null 2>&1; then fail "existing tag accepted"; fi
# add-on-only release: integration unchanged since v$next -> manifest stays at $next
echo "# addon change" >> addon/s8_local/DOCS.md && python3 scripts/sync_dev_addon.py >/dev/null
git commit -qam "addon only"
n2="$a.$b.$((c + 2))"
out="$(scripts/release.sh "$n2")"
case "$out" in *"add-on only release"*) ;; *) fail "addon-only not detected: $out" ;; esac
grep -q "\"version\": \"$next\"" custom_components/s8_local/manifest.json || fail "manifest bumped on addon-only release"
grep -q "^version: \"$n2\"" addon/s8_local/config.yaml || fail "addon version on addon-only release"
# integration change -> manifest bumped
echo "# x" >> custom_components/s8_local/const_test_marker.py && git add -A && git commit -qm "integration"
n3="$a.$b.$((c + 3))"
out="$(scripts/release.sh "$n3")"
case "$out" in *"integration changed"*) ;; *) fail "integration change not detected: $out" ;; esac
grep -q "\"version\": \"$n3\"" custom_components/s8_local/manifest.json || fail "manifest not bumped on integration change"
echo "release.sh tests: OK"
