"""Fresh-install entity ids are part of the public surface (dashboard strategy, blueprints,
docs/dashboard.yaml): a fresh setup must keep producing exactly these unique_id -> entity_id
pairs. Regenerate tests/fixtures/entity_ids.json only for a deliberate, documented change."""
from __future__ import annotations

import json
import os
from pathlib import Path

from homeassistant.helpers import entity_registry as er

FIXTURE = Path(__file__).parent / 'fixtures' / 'entity_ids.json'


async def test_fresh_install_entity_ids(hass, loaded) -> None:
    reg = er.async_get(hass)
    got = {e.unique_id: e.entity_id
           for e in er.async_entries_for_config_entry(reg, loaded.entry_id)}
    if os.environ.get('S8_WRITE_ENTITY_IDS'):
        FIXTURE.write_text(json.dumps(dict(sorted(got.items())), indent=2) + '\n')
    assert got == json.loads(FIXTURE.read_text())


async def test_every_entity_is_translated(hass, loaded) -> None:
    """entity-translations: every entity but the vacuum (named after the device) has a
    translation_key whose English name is in strings.json."""
    strings = json.loads((Path(__file__).parent.parent / 'custom_components' / 's8_local'
                          / 'strings.json').read_text())
    assert strings == json.loads((Path(__file__).parent.parent / 'custom_components' / 's8_local'
                                  / 'translations' / 'en.json').read_text())
    reg = er.async_get(hass)
    for e in er.async_entries_for_config_entry(reg, loaded.entry_id):
        if e.domain == 'vacuum':
            assert e.translation_key is None and e.original_name is None
            continue
        assert e.translation_key, e.entity_id
        assert 'name' in strings['entity'][e.domain][e.translation_key], e.entity_id


async def test_icons_from_translations(hass, loaded) -> None:
    """icon-translations: no hardcoded icons; every translated entity without a device class
    has an icon in icons.json."""
    icons = json.loads((Path(__file__).parent.parent / 'custom_components' / 's8_local'
                        / 'icons.json').read_text())['entity']
    reg = er.async_get(hass)
    for e in er.async_entries_for_config_entry(reg, loaded.entry_id):
        assert e.original_icon is None, e.entity_id
        if e.translation_key and not e.original_device_class:
            assert 'default' in icons[e.domain][e.translation_key], e.entity_id


async def test_device_classes_and_units(hass, loaded) -> None:
    """entity-device-class: device/state classes and native units."""
    def st(eid):
        return hass.states.get(eid).attributes
    b = st('sensor.360_s8_robot_vacuum_battery')
    assert (b['device_class'], b['state_class'], b['unit_of_measurement']) == ('battery', 'measurement', '%')
    t = st('sensor.360_s8_robot_vacuum_current_clean_time')
    assert (t['device_class'], t['state_class'], t['unit_of_measurement']) == ('duration', 'measurement', 'min')
    a = st('sensor.360_s8_robot_vacuum_current_clean_area')
    assert (a['device_class'], a['state_class'], a['unit_of_measurement']) == ('area', 'measurement', 'm²')
    f = st('sensor.360_s8_robot_vacuum_filter_remaining')
    assert (f['state_class'], f['unit_of_measurement']) == ('measurement', '%')
    assert st('sensor.360_s8_robot_vacuum_last_clean')['device_class'] == 'timestamp'
    assert st('button.360_s8_robot_vacuum_restart_robot')['device_class'] == 'restart'
    assert st('binary_sensor.360_s8_robot_vacuum_problem')['device_class'] == 'problem'


async def test_entity_categories_and_disabled_defaults(hass, loaded) -> None:
    """entity-category / entity-disabled-by-default as documented in docs/INTEGRATION.md."""
    reg = er.async_get(hass)
    entries = {e.unique_id: e for e in er.async_entries_for_config_entry(reg, loaded.entry_id)}
    diagnostic = {'360_s8_mode', '360_s8_suction', '360_s8_water', '360_s8_last_error',
                  '360_s8_saved_floors', '360_s8_robot_online', '360_s8_last_event', '360_s8_zones'}
    config = {'360_s8_auto_wake', '360_s8_do_not_disturb', '360_s8_schedule_a1', '360_s8_setting_volume',
              '360_s8_button_reboot'} | {u for u in entries if u.startswith(('360_s8_setting_',
                                                                               '360_s8_button_reset_'))}
    assert {u for u, e in entries.items() if e.entity_category == 'diagnostic'} == diagnostic
    assert {u for u, e in entries.items() if e.entity_category == 'config'} == config
    assert {u for u, e in entries.items() if e.disabled_by} == {
        '360_s8_suction', '360_s8_water', '360_s8_saved_floors'}
