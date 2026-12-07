"""Exception translations: every raised HomeAssistantError carries a translation key that
exists in strings.json, and the user sees the translated message."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.s8_local.const import DOMAIN

from .conftest import FakeBridge

PKG = Path(__file__).parent.parent / 'custom_components' / DOMAIN
VACUUM = 'vacuum.360_s8_robot_vacuum'
EXC = {'HomeAssistantError', 'ServiceValidationError', 'ConfigEntryNotReady',
       'ConfigEntryAuthFailed', 'UpdateFailed', 'ConfigEntryError'}


def _exception_calls():
    for path in sorted(PKG.glob('*.py')):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, 'id', None) in EXC:
                yield path.name, node


def test_every_exception_is_translated() -> None:
    strings = json.loads((PKG / 'strings.json').read_text())
    en = json.loads((PKG / 'translations' / 'en.json').read_text())
    assert strings['exceptions'] == en['exceptions']
    used = set()
    calls = list(_exception_calls())
    assert len(calls) > 20
    for name, node in calls:
        kw = {k.arg: k.value for k in node.keywords}
        assert not node.args, f'{name}:{node.lineno} raises with a literal message'
        assert isinstance(kw.get('translation_domain'), ast.Name), f'{name}:{node.lineno}'
        key = kw['translation_key'].value  # type: ignore[attr-defined]
        assert key in strings['exceptions'], f'{name}:{node.lineno} {key}'
        used.add(key)
    assert used == set(strings['exceptions']), 'unused exception strings'


async def test_translated_messages(hass, loaded, bridge: FakeBridge) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, 'delete_schedule', {'schedule': 9}, blocking=True)
    assert err.value.translation_key == 'no_schedule'
    assert str(err.value) == '360 S8: no schedule #9'

    bridge.post_errors['/api/command/start'] = (409, 'robot is asleep')
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call('vacuum', 'start', {'entity_id': VACUUM}, blocking=True)
    assert err.value.translation_key == 'bridge_refused'
    assert str(err.value) == '360 S8: robot is asleep'

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, 'add_schedule', {'config_entry_id': 'nope'},
                                       blocking=True)
    assert str(err.value) == '360 S8: config entry nope not found'


async def test_select_unknown_map(hass, loaded) -> None:
    from custom_components.s8_local.select import S8MapSelect
    ent = next(e for e in hass.data['entity_components']['select'].entities
               if isinstance(e, S8MapSelect))
    with pytest.raises(ServiceValidationError) as err:
        await ent.async_select_option('Nope')
    assert str(err.value) == '360 S8: unknown map Nope'
