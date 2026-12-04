"""YAML-imported config flow for an authenticated local bridge."""
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import aiohttp
from . import DOMAIN,CONF_TOKEN

class S8ConfigFlow(config_entries.ConfigFlow,domain=DOMAIN):
    VERSION=1
    async def async_step_import(self,user_input):
        host=user_input[CONF_HOST]
        await self.async_set_unique_id(host)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=f'360 S8 ({host})',data=user_input)
    async def async_step_user(self,user_input=None):
        errors={}
        if user_input:
            host=user_input[CONF_HOST];token=user_input[CONF_TOKEN]
            try:
                session=async_get_clientsession(self.hass)
                async with session.get(f'http://{host}:8787/api/status',
                    headers={'Authorization':'Bearer '+token},timeout=aiohttp.ClientTimeout(total=5)) as response:
                    response.raise_for_status()
            except (aiohttp.ClientError,TimeoutError): errors['base']='cannot_connect'
            else:
                await self.async_set_unique_id(host)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=f'360 S8 ({host})',data=user_input)
        return self.async_show_form(step_id='user',data_schema=vol.Schema({
            vol.Required(CONF_HOST):str,vol.Required(CONF_TOKEN):str}),errors=errors)
