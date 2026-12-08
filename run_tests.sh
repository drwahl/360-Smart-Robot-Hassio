#!/bin/bash
# Run every test suite in the repo. Usage: ./run_tests.sh
set -eo pipefail
cd "$(dirname "$0")"
( cd bridge && python3 -W ignore::ResourceWarning -m unittest discover -p 'test_*.py' 2>&1 | tail -3 )
[ -f proxy-patches/test_area_setting.py ] && ( cd proxy-patches && PYTHONPATH=../bridge python3 -W ignore::ResourceWarning -m unittest test_area_setting 2>&1 | tail -3 )
( cd deploy && python3 -W ignore::ResourceWarning -m unittest discover -p 'test_*.py' 2>&1 | tail -3 )
[ -f proxy-patches/test_push_steering.py ] && ( cd proxy-patches && python3 -m unittest test_push_steering 2>&1 | tail -3 )
( cd proxy-patches && python3 -W ignore::ResourceWarning -m unittest test_local_cloud 2>&1 | tail -3 )
( cd proxy-patches && python3 -m unittest test_robot_push 2>&1 | tail -3 )
( cd custom_components/s8_local/www && for t in card_*_test.js; do
    if [ "$t" = card_math_test.js ]; then
      node "$t" '{"width":400,"height":219,"resolution":0.05,"x_min":-11.25,"y_min":-1.15}'
    else node "$t"; fi
  done )
python3 -m py_compile custom_components/s8_local/*.py
bash addon/s8_local/test_s8_iptables.sh
bash addon/s8_local/test_run_sh.sh
python3 scripts/sync_dev_addon.py --check
bash scripts/test_release.sh
if python3 -c 'import yaml' 2>/dev/null; then python3 scripts/check_metadata.py; python3 scripts/check_blueprints.py
  python3 scripts/check_quality_scale.py
else echo "SKIP scripts/check_metadata.py, scripts/check_blueprints.py, scripts/check_quality_scale.py (no PyYAML; CI runs them)"; fi
if python3 -c 'import homeassistant' 2>/dev/null; then python3 scripts/validate_blueprints_ha.py
else echo "SKIP scripts/validate_blueprints_ha.py (no homeassistant; CI installs it)"; fi
HA_PY="${S8_HA_TEST_PYTHON:-.venv/bin/python}"
if [ -x "$HA_PY" ] && "$HA_PY" -c 'import pytest_homeassistant_custom_component' 2>/dev/null; then
  "$HA_PY" -m pytest -q -p no:cacheprovider --cov=custom_components.s8_local --cov-report=term 2>&1 | tail -4
  if "$HA_PY" -c 'import mypy' 2>/dev/null; then "$HA_PY" -m mypy
  else echo "SKIP mypy (not installed in $HA_PY; pip install -r tests/requirements.txt; CI runs it)"; fi
else echo "SKIP tests/ (HA integration tests; set S8_HA_TEST_PYTHON or create .venv, see tests/README.md; CI runs them)"; fi
echo ALL-TESTS-RAN
