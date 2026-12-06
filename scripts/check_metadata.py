#!/usr/bin/env python3
"""Validate add-on / HACS metadata (CI and run_tests.sh; needs PyYAML).

- every YAML file parses; options == schema keys in both add-ons;
- translations/en.yaml has a name and description for every schema option and nothing else;
- add-on image names, slugs and dev stage are as expected;
- discovery lists s8_local; robot_ip schema accepts empty or IPv4 only;
- stable add-on version == custom_components/s8_local/manifest.json version.
"""
import json
import os
import re
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
errors = []


def load(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return yaml.safe_load(f)


def check(cond, msg):
    if not cond:
        errors.append(msg)


load('repository.yaml')
json.load(open(os.path.join(ROOT, 'hacs.json')))
manifest = json.load(open(os.path.join(ROOT, 'custom_components/s8_local/manifest.json')))

for addon, image in (('s8_local', 'ghcr.io/drwahl/{arch}-addon-s8_local'),
                     ('s8_local_dev', 'ghcr.io/drwahl/{arch}-addon-s8_local_dev')):
    d = f'addon/{addon}'
    c = load(f'{d}/config.yaml')
    load(f'{d}/build.yaml')
    check(c['slug'] == addon, f'{d}: slug {c["slug"]!r}')
    check(c.get('image') == image, f'{d}: image {c.get("image")!r} != {image!r}')
    check(set(c['options']) == set(c['schema']), f'{d}: options/schema mismatch')
    check(set(c['arch']) == {'amd64', 'aarch64'}, f'{d}: arch {c["arch"]}')
    t = load(f'{d}/translations/en.yaml')
    conf = t.get('configuration', {})
    check(set(conf) == set(c['schema']),
          f'{d}: translations/en.yaml options differ from schema: '
          f'missing {sorted(set(c["schema"]) - set(conf))}, extra {sorted(set(conf) - set(c["schema"]))}')
    for k, v in conf.items():
        check(isinstance(v, dict) and v.get('name') and v.get('description'),
              f'{d}: translation for {k} needs name and description')
    check(set(t.get('network', {})) <= set(c.get('ports', {})), f'{d}: network translations vs ports')
    check(os.path.exists(os.path.join(ROOT, d, 'DOCS.md')), f'{d}: DOCS.md missing')
    check('s8_local' in c.get('discovery', []), f'{d}: discovery must list s8_local')
    m = re.fullmatch(r'match\((.*)\)\??', str(c['schema'].get('robot_ip', '')))
    check(m is not None, f'{d}: robot_ip must be a match() schema')
    if m:
        for v, ok in (('', True), ('192.0.2.67', True), ('192.0.2.256', False), ('192.0.2', False),
                      ('robot', False)):
            check(bool(re.match(m.group(1), v)) == ok, f'{d}: robot_ip schema on {v!r}')

stable = load('addon/s8_local/config.yaml')
dev = load('addon/s8_local_dev/config.yaml')
check(re.fullmatch(r'\d+\.\d+\.\d+', str(stable['version'])), f'stable version {stable["version"]!r} not X.Y.Z')
check(re.fullmatch(r'\d+\.\d+\.\d+-dev\.\d+', str(dev['version'])), f'dev version {dev["version"]!r} not X.Y.Z-dev.N')
check(dev.get('stage') == 'experimental', 'dev add-on must be stage: experimental')
check(manifest['version'] == str(stable['version']),
      f'manifest.json version {manifest["version"]} != stable add-on version {stable["version"]}')

# Every Dockerfile COPY source from addon/ must be re-included in .dockerignore.
allowed = [ln[1:].strip() for ln in open(os.path.join(ROOT, '.dockerignore')) if ln.startswith('!')]
for ln in open(os.path.join(ROOT, 'addon/s8_local/Dockerfile')):
    if ln.startswith('COPY addon/'):
        src = ln.split()[1]
        check(any(src == a or src.startswith(a.rstrip('/') + '/') for a in allowed),
              f'.dockerignore does not include Dockerfile COPY source {src}')

if errors:
    print('metadata check FAILED:\n  ' + '\n  '.join(errors), file=sys.stderr)
    sys.exit(1)
print('add-on/HACS metadata: OK')
