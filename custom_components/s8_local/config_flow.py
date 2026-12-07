"""Config flow: Supervisor discovery from the 360 S8 Local add-on, manual setup, YAML import."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import aiohttp
import probatio as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .const import CONF_TOKEN, DOMAIN
from .setup_helpers import (ADDON_UNIQUE_ID, DEFAULT_PORT, base_url, discovery_data, entry_port,
                            matching_entry)


class S8ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    _discovered: dict[str, Any] | None = None
    _addon_name = '360 S8 Local'

    async def _check(self, host: str, port: int, token: str) -> str | None:
        """None if the bridge answers with this token, else an error key for the form."""
        try:
            session = async_get_clientsession(self.hass)
            async with session.get(base_url(host, port) + '/api/status',
                                   headers={'Authorization': 'Bearer ' + token},
                                   timeout=aiohttp.ClientTimeout(total=5)) as response:
                response.raise_for_status()
        except aiohttp.ClientResponseError as exc:
            return 'invalid_auth' if exc.status in (401, 403) else 'cannot_connect'
        except (aiohttp.ClientError, TimeoutError):
            return 'cannot_connect'
        return None

    async def async_step_import(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Legacy `s8_local:` YAML. Never adds a second entry for the same robot: once any
        entry exists (e.g. the add-on's discovered one), the YAML block is ignored."""
        if self._async_current_entries(include_ignore=False):
            return self.async_abort(reason='already_configured')
        host = user_input[CONF_HOST]
        await self.async_set_unique_id(host)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=f'360 S8 ({host})', data=user_input)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input:
            host = user_input[CONF_HOST].strip()
            port = int(user_input.get(CONF_PORT) or DEFAULT_PORT)
            token = user_input[CONF_TOKEN]
            if error := await self._check(host, port, token):
                errors['base'] = error
            else:
                await self.async_set_unique_id(host if port == DEFAULT_PORT else f'{host}:{port}')
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f'360 S8 ({host})',
                    data={CONF_HOST: host, CONF_PORT: port, CONF_TOKEN: token})
        user_input = user_input or {}
        return self.async_show_form(step_id='user', data_schema=vol.Schema({
            vol.Required(CONF_HOST, default=user_input.get(CONF_HOST, '127.0.0.1')): str,
            vol.Required(CONF_PORT, default=user_input.get(CONF_PORT, DEFAULT_PORT)):
                vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
            vol.Required(CONF_TOKEN): str}), errors=errors)

    async def async_step_hassio(self, discovery_info: HassioServiceInfo) -> ConfigFlowResult:
        """The 360 S8 Local add-on announced its bridge (host, port, token)."""
        try:
            data = discovery_data(discovery_info.config)
        except (ValueError, TypeError):
            return self.async_abort(reason='invalid_discovery_info')
        self._addon_name = (discovery_info.config.get('addon') or discovery_info.name
                            or self._addon_name)

        # Take over the add-on's own entry or a manual entry for the same bridge: refresh its
        # host/port/token (generated token, port change) and stop here.
        entries = self._async_current_entries(include_ignore=False)
        idx = matching_entry([(e.unique_id, e.data) for e in entries], data)
        if idx is not None:
            entry = entries[idx]
            new = {**entry.data, **data}
            if new != dict(entry.data) or entry.unique_id != ADDON_UNIQUE_ID:
                self.hass.config_entries.async_update_entry(entry, data=new,
                                                            unique_id=ADDON_UNIQUE_ID)
                self.hass.async_create_task(self.hass.config_entries.async_reload(entry.entry_id))
            return self.async_abort(reason='already_configured')

        await self.async_set_unique_id(ADDON_UNIQUE_ID)
        self._abort_if_unique_id_configured(updates=data)
        self._discovered = data
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(self, user_input: dict[str, Any] | None = None
                                        ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        data = self._discovered
        assert data is not None  # only reachable from async_step_hassio
        if user_input is not None:
            if not (error := await self._check(data[CONF_HOST], data[CONF_PORT], data[CONF_TOKEN])):
                return self.async_create_entry(title='360 S8', data=data)
            errors['base'] = error
        return self.async_show_form(
            step_id='hassio_confirm', errors=errors,
            description_placeholders={'addon': self._addon_name})

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None
                                     ) -> ConfigFlowResult:
        """Change host, port or token of an existing entry (bridge moved, port or token changed)."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = int(user_input[CONF_PORT])
            token = (user_input.get(CONF_TOKEN) or '').strip() or entry.data[CONF_TOKEN]
            if not (error := await self._check(host, port, token)):
                unique_id = entry.unique_id
                if unique_id != ADDON_UNIQUE_ID:  # manual entries are keyed by host[:port]
                    unique_id = host if port == DEFAULT_PORT else f'{host}:{port}'
                    if unique_id != entry.unique_id:
                        await self.async_set_unique_id(unique_id)
                        self._abort_if_unique_id_configured()
                return self.async_update_reload_and_abort(
                    entry, unique_id=unique_id,
                    data_updates={CONF_HOST: host, CONF_PORT: port, CONF_TOKEN: token})
            errors['base'] = error
        # The token is never shown; leave it empty to keep the current one.
        current = {CONF_HOST: entry.data[CONF_HOST], CONF_PORT: entry_port(entry.data),
                   **(user_input or {})}
        return self.async_show_form(step_id='reconfigure', errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_HOST, default=current[CONF_HOST]): str,
            vol.Required(CONF_PORT, default=current[CONF_PORT]):
                vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
            vol.Optional(CONF_TOKEN): str}))

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The bridge rejected the stored token (401/403): ask for the current one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None
                                        ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            if not (error := await self._check(entry.data[CONF_HOST], entry_port(entry.data), token)):
                return self.async_update_reload_and_abort(entry, data_updates={CONF_TOKEN: token})
            errors['base'] = error
        return self.async_show_form(
            step_id='reauth_confirm', errors=errors,
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}),
            description_placeholders={'host': base_url(entry.data[CONF_HOST], entry_port(entry.data))})
