#!/usr/bin/env python3
"""Guard custom_components/s8_local/quality_scale.yaml (CI and run_tests.sh; needs PyYAML).

Fails when:
- a rule of the Integration Quality Scale tiers (bronze..platinum, list below) is missing;
- a rule is `todo` (the integration targets Platinum: everything is done or exempt);
- an `exempt` rule has no comment explaining why;
- a status is not done/todo/exempt, or the file lists a rule that isn't in the official list.

Official rule list: https://developers.home-assistant.io/docs/core/integration-quality-scale/rules
(mirrors homeassistant/script/hassfest/quality_scale.py); update RULES when HA adds rules.
"""
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, 'custom_components', 's8_local', 'quality_scale.yaml')

RULES = {
    'bronze': [
        'action-setup', 'appropriate-polling', 'brands', 'common-modules',
        'config-flow-test-coverage', 'config-flow', 'dependency-transparency', 'docs-actions',
        'docs-triggers', 'docs-conditions', 'docs-high-level-description', 'docs-installation-instructions',
        'docs-removal-instructions', 'entity-event-setup', 'entity-unique-id', 'has-entity-name',
        'runtime-data', 'test-before-configure', 'test-before-setup', 'unique-config-entry',
    ],
    'silver': [
        'action-exceptions', 'config-entry-unloading', 'docs-configuration-parameters',
        'docs-installation-parameters', 'entity-unavailable', 'integration-owner',
        'log-when-unavailable', 'parallel-updates', 'reauthentication-flow', 'test-coverage',
    ],
    'gold': [
        'devices', 'diagnostics', 'discovery-update-info', 'discovery', 'docs-data-update',
        'docs-examples', 'docs-known-limitations', 'docs-supported-devices',
        'docs-supported-functions', 'docs-troubleshooting', 'docs-use-cases', 'dynamic-devices',
        'entity-category', 'entity-device-class', 'entity-disabled-by-default',
        'entity-translations', 'exception-translations', 'icon-translations',
        'reconfiguration-flow', 'repair-issues', 'stale-devices',
    ],
    'platinum': ['async-dependency', 'inject-websession', 'strict-typing'],
}
STATUSES = {'done', 'todo', 'exempt'}


def check(rules: object) -> list[str]:
    errors = []
    if not isinstance(rules, dict):
        return ['quality_scale.yaml: top-level `rules:` mapping missing']
    known = {r for tier in RULES.values() for r in tier}
    for tier, names in RULES.items():
        for name in names:
            if name not in rules:
                errors.append(f'{name} ({tier}) is missing')
    for name, value in rules.items():
        if name not in known:
            errors.append(f'{name}: not a quality scale rule')
        if isinstance(value, dict):
            status, comment = value.get('status'), value.get('comment')
        else:
            status, comment = value, None
        if status not in STATUSES:
            errors.append(f'{name}: status {status!r} is not one of {sorted(STATUSES)}')
        elif status == 'todo':
            errors.append(f'{name}: todo{f" ({comment})" if comment else ""}')
        elif status == 'exempt' and not str(comment or '').strip():
            errors.append(f'{name}: exempt without a comment')
    return errors


def main() -> int:
    with open(PATH, encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    errors = check(data.get('rules'))
    for e in errors:
        print(f'quality_scale.yaml: {e}', file=sys.stderr)
    if errors:
        return 1
    print('quality_scale.yaml: OK (Platinum: every rule done or exempt with a reason)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
