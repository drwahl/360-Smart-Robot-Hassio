#!/usr/bin/env python3
"""Validate the blueprints with Home Assistant itself (optional; needs `pip install homeassistant`).

For every blueprints/automation/s8_local/*.yaml: blueprint schema + selectors, then the
automation it produces (sample inputs, and required-only inputs with defaults) through HA's
automation config validation (triggers, conditions, actions).

Usage: <python with homeassistant> scripts/validate_blueprints_ha.py
"""
import asyncio
import glob
import os
import sys
import tempfile

from homeassistant import bootstrap, loader
from homeassistant.components.automation import config as automation_config
from homeassistant.components.blueprint import models
from homeassistant.components.blueprint.schemas import BLUEPRINT_SCHEMA
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import selector
from homeassistant.util.yaml import load_yaml_dict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = {  # placeholder entity ids only
    'problem_sensor': 'binary_sensor.my_robot_problem', 'error_sensor': 'sensor.my_robot_error_state',
    'event_sensor': 'sensor.my_robot_last_event',
    'consumables': ['sensor.my_robot_filter_remaining', 'sensor.my_robot_sensor_remaining'],
    'vacuum': 'vacuum.my_robot', 'battery_sensor': 'sensor.my_robot_battery',
    'last_clean_sensor': 'sensor.my_robot_last_clean', 'area_sensor': 'sensor.my_robot_current_clean_area',
    'time_sensor': 'sensor.my_robot_current_clean_time', 'people': ['person.someone'],
    'connected_sensor': 'sensor.my_robot_robot_connected',
    'notify_actions': [{'action': 'notify.notify', 'data': {'title': '{{ title }}', 'message': '{{ message }}'}}],
}


async def main():
    hass = HomeAssistant(tempfile.mkdtemp())
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await bootstrap.async_load_base_functionality(hass)
    bad = 0
    for path in sorted(glob.glob(os.path.join(ROOT, 'blueprints', 'automation', 's8_local', '*.yaml'))):
        name = os.path.basename(path)
        try:
            bp = models.Blueprint(load_yaml_dict(path), expected_domain='automation', schema=BLUEPRINT_SCHEMA)
            for spec in bp.inputs.values():
                if spec and 'selector' in spec: selector.validate_selector(spec['selector'])
            for variant in ('sample', 'required-only'):
                inputs = {k: SAMPLE[k] for k in bp.inputs if k in SAMPLE
                          and (variant == 'sample' or 'default' not in (bp.inputs[k] or {}))}
                missing = [k for k in bp.inputs if k not in inputs and 'default' not in (bp.inputs[k] or {})]
                if missing: raise ValueError(f'no sample value for required input(s) {missing}')
                bi = models.BlueprintInputs(bp, {'use_blueprint': {'path': name, 'input': inputs}})
                bi.validate()
                await automation_config._async_validate_config_item(hass, bi.async_substitute(), True, False)
                print(f'OK   {name} ({variant})')
        except Exception as exc:  # noqa: BLE001 - report every file
            bad += 1
            print(f'FAIL {name}: {exc!r}')
    await hass.async_stop(force=True)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    asyncio.run(main())
