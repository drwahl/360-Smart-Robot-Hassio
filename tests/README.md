# Integration tests (`custom_components/s8_local`)

Home Assistant tests for the integration, run with
[pytest-homeassistant-custom-component](https://github.com/MatthieuDartiailh/pytest-homeassistant-custom-component)
against a fake bridge (`conftest.py`, served through `aioclient_mock`). No real bridge, robot
or cloud is contacted; data are placeholders (192.0.2.x, synthetic map ids).

```sh
python3.14 -m venv .venv && .venv/bin/pip install -r tests/requirements.txt
.venv/bin/python -m pytest --cov=custom_components.s8_local --cov-report=term-missing
```

`run_tests.sh` runs them when `S8_HA_TEST_PYTHON` points at such an interpreter (or `.venv/`
exists); CI's `integration` job always runs them with coverage.
Both also run `python -m mypy` (strict, settings in `mypy.ini`, scoped to
`custom_components/s8_local`); mypy is pinned in `tests/requirements.txt`.

- `test_config_flow.py`: user, errors, Supervisor discovery (+confirm, takeover), YAML import, reauth.
- `test_init.py`: setup/unload, ConfigEntryNotReady / reauth on 401/403, unavailable + recovery logging.
- `test_services.py`: every `s8_local.*` action, entity actions, error mapping, entity_id/unique_id stability.
- `test_entities.py`, `test_card.py`: entity edge cases, schedules, migrations, map-card websocket/view.
