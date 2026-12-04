"""Home Assistant integration for the S8 local bridge.

The bridge stores maps/history itself; this integration never talks to the vendor
cloud. The only robot command is switching the multi-story map (bridge opt-in).
"""
import logging
import aiohttp
import voluptuous as vol
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.const import CONF_HOST
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from datetime import timedelta

DOMAIN = 's8_local'
CONF_TOKEN = 'token'
PLATFORMS = ['sensor','camera','select']
CONFIG_SCHEMA = vol.Schema({
    DOMAIN: vol.Schema({vol.Required(CONF_HOST): cv.string, vol.Required(CONF_TOKEN): cv.string})
}, extra=vol.ALLOW_EXTRA)
_LOGGER=logging.getLogger(__name__)

class S8Coordinator(DataUpdateCoordinator):
    def __init__(self,hass,host,token):
        super().__init__(hass,_LOGGER,name='360 S8 local',update_interval=timedelta(seconds=15))
        self.base=f'http://{host}:8787'
        self.headers={'Authorization':'Bearer '+token}
    async def get(self,path,as_bytes=False):
        session=async_get_clientsession(self.hass)
        async with session.get(self.base+path,headers=self.headers,timeout=aiohttp.ClientTimeout(total=10)) as response:
            response.raise_for_status()
            return await response.read() if as_bytes else await response.json()
    async def post(self,path,body=None):
        session=async_get_clientsession(self.hass)
        async with session.post(self.base+path,headers=self.headers,json=body,
                                timeout=aiohttp.ClientTimeout(total=15)) as response:
            if response.status >= 400:
                try: msg=(await response.json()).get('error') or response.reason
                except (aiohttp.ContentTypeError, ValueError): msg=response.reason
                raise aiohttp.ClientResponseError(response.request_info,response.history,
                                                  status=response.status,message=msg)
            return await response.json()
    async def _async_update_data(self):
        try:
            status=await self.get('/api/status')
            materials=await self.get('/api/materials')
            maps=await self.get('/api/maps')
            stories=await self.get('/api/stories')
            return {'status':status,'materials':materials,'maps':maps,'stories':stories}
        except (aiohttp.ClientError,TimeoutError,ValueError) as exc:
            raise UpdateFailed(f'local bridge unavailable: {exc}') from exc

async def async_setup(hass,config):
    if DOMAIN in config:
        hass.async_create_task(hass.config_entries.flow.async_init(
            DOMAIN,context={'source':SOURCE_IMPORT},data=dict(config[DOMAIN])))
    return True

async def async_setup_entry(hass,entry):
    coordinator=S8Coordinator(hass,entry.data[CONF_HOST],entry.data[CONF_TOKEN])
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN,{})[entry.entry_id]=coordinator
    await hass.config_entries.async_forward_entry_setups(entry,PLATFORMS)
    return True

async def async_unload_entry(hass,entry):
    ok=await hass.config_entries.async_unload_platforms(entry,PLATFORMS)
    if ok: hass.data[DOMAIN].pop(entry.entry_id,None)
    return ok
