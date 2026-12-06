#!/usr/bin/env python3
"""Keep the dev add-on (addon/s8_local_dev) in sync with the stable one (addon/s8_local).

addon/s8_local is the single source. The dev add-on gets:
  - config.yaml: stable config.yaml with dev name/slug/image/url/description and
    `stage: experimental`; its own `version` is kept (CI bumps it on every push to main);
  - DOCS.md, translations/*.yaml, build.yaml: identical copies.
The Dockerfile and run.sh are NOT copied: CI builds both add-ons from
addon/s8_local/Dockerfile with the repository root as build context.

Usage: scripts/sync_dev_addon.py          write the dev files
       scripts/sync_dev_addon.py --check  exit 1 if they differ (run_tests.sh / CI)
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'addon', 's8_local')
DST = os.path.join(ROOT, 'addon', 's8_local_dev')
COPIED = ['DOCS.md', 'build.yaml']
BINARY = ['icon.png', 'logo.png']  # add-on store images (scripts/make_icons.py)
DEFAULT_DEV_VERSION = '0.3.0-dev.0'


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def sub1(pattern, repl, text):
    new, n = re.subn(pattern, repl, text, count=1, flags=re.M)
    if n != 1:
        raise SystemExit(f'sync_dev_addon: pattern not found in stable config.yaml: {pattern}')
    return new


def dev_version():
    path = os.path.join(DST, 'config.yaml')
    if os.path.exists(path):
        m = re.search(r'^version:\s*"?([^"\s]+)"?\s*$', read(path), re.M)
        if m:
            return m.group(1)
    return DEFAULT_DEV_VERSION


def dev_config(stable, version):
    c = stable
    c = sub1(r'^name: .*$', 'name: 360 S8 Local (dev)', c)
    c = sub1(r'^version: .*$', f'version: "{version}"', c)
    # Replace the stable slug/comment/image block with the dev one.
    c = sub1(r'^slug: s8_local\n(?:#.*\n)*image: .*$',
             '# GENERATED from addon/s8_local/config.yaml by scripts/sync_dev_addon.py; edit\n'
             '# the stable file and re-run the script. `version` is bumped by CI on every push\n'
             '# to main (.github/workflows/build.yml), which makes "Update" appear in HA.\n'
             'slug: s8_local_dev\n'
             'image: ghcr.io/drwahl/{arch}-addon-s8_local_dev\n'
             'stage: experimental', c)
    c = sub1(r'^description: (.*)$', r'description: "[dev, tracks main] \1"', c)
    c = sub1(r'^url: .*$',
             'url: https://github.com/drwahl/360-Smart-Robot-Hassio/tree/main/addon/s8_local_dev', c)
    return c


def expected():
    files = {'config.yaml': dev_config(read(os.path.join(SRC, 'config.yaml')), dev_version())}
    for name in COPIED:
        if os.path.exists(os.path.join(SRC, name)):
            files[name] = read(os.path.join(SRC, name))
    for name in BINARY:
        if os.path.exists(os.path.join(SRC, name)):
            with open(os.path.join(SRC, name), 'rb') as f:
                files[name] = f.read()
    tdir = os.path.join(SRC, 'translations')
    if os.path.isdir(tdir):
        for name in sorted(os.listdir(tdir)):
            files[os.path.join('translations', name)] = read(os.path.join(tdir, name))
    return files


def main(argv):
    check = '--check' in argv
    bad = []
    for rel, content in expected().items():
        path = os.path.join(DST, rel)
        binary = isinstance(content, bytes)
        if os.path.exists(path):
            with open(path, 'rb') as f:
                raw = f.read()
            current = raw if binary else raw.decode('utf-8')
        else:
            current = None
        if current == content:
            continue
        if check:
            bad.append(rel)
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                f.write(content if isinstance(content, bytes) else content.encode('utf-8'))
            print(f'wrote addon/s8_local_dev/{rel}')
    # Stale translations in the dev add-on.
    tdir = os.path.join(DST, 'translations')
    if os.path.isdir(tdir):
        for name in os.listdir(tdir):
            if not os.path.exists(os.path.join(SRC, 'translations', name)):
                bad.append(os.path.join('translations', name))
    if bad:
        print('dev add-on out of sync with addon/s8_local: ' + ', '.join(sorted(bad)) +
              '\nrun scripts/sync_dev_addon.py', file=sys.stderr)
        return 1
    if check:
        print('dev add-on in sync: OK')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
