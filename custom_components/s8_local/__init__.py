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
CONF_AUTO_WAKE = 'auto_wake'
PLATFORMS = ['sensor','camera','select','binary_sensor','vacuum','switch','number','button']
CONFIG_SCHEMA = vol.Schema({
    DOMAIN: vol.Schema({vol.Required(CONF_HOST): cv.string, vol.Required(CONF_TOKEN): cv.string})
}, extra=vol.ALLOW_EXTRA)
_LOGGER=logging.getLogger(__name__)

class S8Coordinator(DataUpdateCoordinator):
    def __init__(self,hass,host,token,auto_wake=False):
        super().__init__(hass,_LOGGER,name='360 S8 local',update_interval=timedelta(seconds=15))
        self.base=f'http://{host}:8787'
        self.headers={'Authorization':'Bearer '+token}
        self.auto_wake=auto_wake
    async def get(self,path,as_bytes=False,timeout=10):
        session=async_get_clientsession(self.hass)
        async with session.get(self.base+path,headers=self.headers,timeout=aiohttp.ClientTimeout(total=timeout)) as response:
            response.raise_for_status()
            return await response.read() if as_bytes else await response.json()
    async def post(self,path,body=None,timeout=15):
        # Commands/schedule writes may wake a dormant robot first (~20-75 s).
        if self.auto_wake and isinstance(body,dict) and (path.startswith('/api/command/') or
                path.startswith('/api/setting/') or path.startswith('/api/schedule/')):
            body={**body,'auto_wake':True}; timeout=max(timeout,150)
        session=async_get_clientsession(self.hass)
        async with session.post(self.base+path,headers=self.headers,json=body,
                                timeout=aiohttp.ClientTimeout(total=timeout)) as response:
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
            alerts=await self.get('/api/alerts?limit=10')
            history=await self.get('/api/history?limit=10')
            return {'status':status,'materials':materials,'maps':maps,'stories':stories,'alerts':alerts,
                    'history':history}
        except (aiohttp.ClientError,TimeoutError,ValueError) as exc:
            raise UpdateFailed(f'local bridge unavailable: {exc}') from exc

async def async_setup(hass,config):
    if DOMAIN in config:
        hass.async_create_task(hass.config_entries.flow.async_init(
            DOMAIN,context={'source':SOURCE_IMPORT},data=dict(config[DOMAIN])))
    return True

async def async_setup_entry(hass,entry):
    coordinator=S8Coordinator(hass,entry.data[CONF_HOST],entry.data[CONF_TOKEN],
                              auto_wake=entry.options.get(CONF_AUTO_WAKE,False))
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN,{})[entry.entry_id]=coordinator
    from .schedule import ScheduleCoordinator
    sched=ScheduleCoordinator(hass,coordinator)
    await sched.async_refresh()  # don't fail setup if the robot is briefly offline
    hass.data[DOMAIN][f'{entry.entry_id}_schedule']=sched
    await hass.config_entries.async_forward_entry_setups(entry,PLATFORMS)
    entry.async_create_background_task(hass,_alert_listener(hass,coordinator),f'{DOMAIN}_alerts')
    _register_services(hass)
    return True


def _register_services(hass):
    """s8_local.add_schedule / update_schedule / delete_schedule / set_do_not_disturb."""
    if hass.services.has_service(DOMAIN,'add_schedule'): return
    from homeassistant.exceptions import HomeAssistantError
    days=vol.All(cv.ensure_list,[vol.In(['sun','mon','tue','wed','thu','fri','sat'])])
    common={vol.Optional('rooms'):vol.All(cv.ensure_list,[vol.Coerce(int)]),
            vol.Optional('suction'):vol.In(['quiet','auto','strong','max']),
            vol.Optional('water'):vol.In([0,1,2,3]),
            vol.Optional('passes'):vol.In([1,2]),
            vol.Optional('enabled'):cv.boolean}

    def _sched():
        for k,v in hass.data[DOMAIN].items():
            if k.endswith('_schedule'): return v
        raise HomeAssistantError('360 S8 not set up')

    def _body(call):
        b={k:v for k,v in call.data.items() if k!='schedule'}
        if 'time' in b: b['time']=b['time'].strftime('%H:%M') if hasattr(b['time'],'strftime') else str(b['time'])[:5]
        if 'at' in b:
            from homeassistant.util import dt as dt_util
            at=b['at']
            if at.tzinfo is None: at=at.replace(tzinfo=dt_util.get_default_time_zone())
            b['at']=int(at.timestamp())
        return b

    def _index(call):
        """`schedule` is the 1-based number shown in HA (cleaning schedules only)."""
        entries=(_sched().data or {}).get('entries') or []
        cleaning=[e for e in entries if e['type']!='do_not_disturb']
        n=call.data['schedule']
        if not 1<=n<=len(cleaning): raise HomeAssistantError(f'no schedule #{n}')
        return cleaning[n-1]['index']

    async def add(call):
        b=_body(call)
        if ('time' in b)==('at' in b): raise HomeAssistantError('give either time+days (repeating) or at (one-off)')
        if 'time' in b and 'days' not in b: b['days']=['sun','mon','tue','wed','thu','fri','sat']
        await _sched().change('/api/schedule/add',b)
    async def update(call):
        await _sched().change(f'/api/schedule/{_index(call)}/update',_body(call))
    async def delete(call):
        await _sched().change(f'/api/schedule/{_index(call)}/delete')
    async def dnd(call):
        b={k:(v.strftime('%H:%M') if hasattr(v,'strftime') else v) for k,v in call.data.items()}
        await _sched().change('/api/schedule/dnd',b)

    hass.services.async_register(DOMAIN,'add_schedule',add,schema=vol.Schema({
        vol.Optional('time'):cv.time, vol.Optional('days'):days, vol.Optional('at'):cv.datetime, **common}))
    hass.services.async_register(DOMAIN,'update_schedule',update,schema=vol.Schema({
        vol.Required('schedule'):vol.All(vol.Coerce(int),vol.Range(min=1)),
        vol.Optional('time'):cv.time, vol.Optional('days'):days, vol.Optional('at'):cv.datetime, **common}))
    hass.services.async_register(DOMAIN,'delete_schedule',delete,schema=vol.Schema({
        vol.Required('schedule'):vol.All(vol.Coerce(int),vol.Range(min=1))}))
    hass.services.async_register(DOMAIN,'set_do_not_disturb',dnd,schema=vol.Schema({
        vol.Optional('start'):cv.time, vol.Optional('end'):cv.time, vol.Optional('enabled'):cv.boolean}))


EVENT_ALERT = f'{DOMAIN}_alert'
PROBLEM_CATEGORIES = {'stuck','brush','dustbin','sensor','lost'}


async def _alert_listener(hass,coordinator):
    """Long-poll the bridge and turn robot problems into HA events + notifications.

    Fires `s8_local_alert` with {code, source, category, message} for automations
    (e.g. notify phones when category == 'stuck').
    """
    import asyncio
    from homeassistant.components import persistent_notification
    seq=None
    while True:
        try:
            if seq is None:  # start from "now"; don't replay old alerts on HA restart
                seq=(await coordinator.get('/api/alerts?limit=1'))['seq']
            session=async_get_clientsession(hass)
            async with session.get(f'{coordinator.base}/api/alerts/wait?after={seq}&timeout=50',
                                   headers=coordinator.headers,timeout=aiohttp.ClientTimeout(total=60)) as r:
                r.raise_for_status(); body=await r.json()
            if body['seq'] < seq:  # bridge restarted; resync without replay
                seq=body['seq']; continue
            seq=body['seq']
            for a in body['alerts']:
                hass.bus.async_fire(EVENT_ALERT,{k:a.get(k) for k in ('source','code','category','message','raised_at')})
                # Every alert is an event (for automations); only real problems become
                # notifications. Informational notices ("cleaning completed", "dormant") are 'other'/'battery' notices.
                if a.get('source')!='notice' or a.get('category') in PROBLEM_CATEGORIES:
                    persistent_notification.async_create(hass,a['message'],title='360 S8 robot vacuum',
                                                         notification_id=f"{DOMAIN}_{a['source']}_{a['code']}")
            if body['alerts']: await coordinator.async_request_refresh()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # bridge down/restarting: back off, keep listening
            _LOGGER.debug('alert listener: %s',exc)
            seq=None
            await asyncio.sleep(10)

async def async_unload_entry(hass,entry):
    ok=await hass.config_entries.async_unload_platforms(entry,PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id,None)
        hass.data[DOMAIN].pop(f'{entry.entry_id}_schedule',None)
        if not any(k.endswith('_schedule') for k in hass.data[DOMAIN]):
            for s in ('add_schedule','update_schedule','delete_schedule','set_do_not_disturb'):
                hass.services.async_remove(DOMAIN,s)
    return ok
