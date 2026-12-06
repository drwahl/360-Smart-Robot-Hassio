#!/usr/bin/env python3
"""Structural checks for the shipped automation blueprints (run_tests.sh / CI; needs PyYAML).

Every blueprints/automation/s8_local/*.yaml:
  - loads with an !input-aware loader and has blueprint name/description/domain/input/source_url;
  - domain is automation and source_url is this repo's blob URL for that exact file;
  - every !input reference names a declared input, every declared input is used;
  - entity selectors for the robot filter on `integration: s8_local`;
  - README.md and the add-on's DOCS.md (in-HA Documentation tab, so absolute links only) each
    have a My Home Assistant import badge for it, so a new blueprint can't go undocumented;
  - every *.yaml anywhere under blueprints/ is in blueprints/automation/s8_local/ (checked above).

Full Home Assistant validation (blueprint schema, selectors, triggers/conditions/actions after
input substitution): scripts/validate_blueprints_ha.py with a Python that has `homeassistant`.
"""
import glob
import os
import sys
import urllib.parse

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BP_DIR = os.path.join(ROOT, 'blueprints', 'automation', 's8_local')
BLOB = 'https://github.com/drwahl/360-Smart-Robot-Hassio/blob/main/blueprints/automation/s8_local/'
IMPORT = 'https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url='
DOCS = ('README.md', 'addon/s8_local/DOCS.md')  # dev DOCS.md is a synced copy


class Input(str):
    pass


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor('!input', lambda loader, node: Input(loader.construct_scalar(node)))


def refs(node):
    if isinstance(node, Input): yield str(node)
    elif isinstance(node, dict):
        for v in node.values(): yield from refs(v)
    elif isinstance(node, list):
        for v in node: yield from refs(v)


def check_file(path, docs):
    errors = []
    name = os.path.basename(path)
    with open(path, encoding='utf-8') as f:
        data = yaml.load(f, Loader=Loader)
    bp = data.get('blueprint') or {}
    for key in ('name', 'description', 'domain', 'input', 'source_url'):
        if not bp.get(key): errors.append(f'{name}: blueprint.{key} missing')
    if bp.get('domain') != 'automation': errors.append(f'{name}: domain {bp.get("domain")!r}')
    if bp.get('source_url') != BLOB + name: errors.append(f'{name}: source_url {bp.get("source_url")!r}')
    inputs = bp.get('input') or {}
    used = set(refs({k: v for k, v in data.items() if k != 'blueprint'}))
    for r in sorted(used - set(inputs)): errors.append(f'{name}: !input {r} not declared')
    for r in sorted(set(inputs) - used): errors.append(f'{name}: input {r} never used')
    for key, spec in inputs.items():
        sel = (spec or {}).get('selector') or {}
        if 'entity' in sel:
            filters = (sel['entity'] or {}).get('filter') or []
            filters = filters if isinstance(filters, list) else [filters]
            domains = {f.get('domain') for f in filters}
            if domains & {'person', 'zone'}: continue
            if not any(f.get('integration') == 's8_local' for f in filters):
                errors.append(f'{name}: input {key} entity selector lacks integration: s8_local')
    for k in ('triggers', 'actions'):
        if not data.get(k): errors.append(f'{name}: no {k}')
    badge = IMPORT + urllib.parse.quote(BLOB + name, safe='')
    for doc, text in docs.items():
        if badge not in text: errors.append(f'{name}: {doc} has no import badge ({badge})')
    return errors


def main():
    files = sorted(glob.glob(os.path.join(BP_DIR, '*.yaml')))
    docs = {}
    for doc in DOCS:
        with open(os.path.join(ROOT, doc), encoding='utf-8') as f:
            docs[doc] = f.read()
    errors = [] if files else ['no blueprints found']
    every = sorted(glob.glob(os.path.join(ROOT, 'blueprints', '**', '*.y*ml'), recursive=True))
    for p in every:
        if os.path.dirname(p) != BP_DIR or not p.endswith('.yaml'):
            errors.append(f'{os.path.relpath(p, ROOT)}: blueprints belong in blueprints/automation/s8_local/*.yaml')
    for p in files: errors += check_file(p, docs)
    for e in errors: print('ERROR', e)
    if errors: sys.exit(1)
    print(f'blueprints OK ({len(files)})')


if __name__ == '__main__':
    main()
