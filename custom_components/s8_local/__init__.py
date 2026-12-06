"""Home Assistant integration for the S8 local bridge.

The bridge stores maps/history itself; this integration never talks to the vendor
cloud. Robot commands go through the bridge and are opt-in there.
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
from .story_list import find_map
from .rules import wants_auto_wake
from .setup_helpers import base_url, entry_port

DOMAIN = 's8_local'
CONF_TOKEN = 'token'
CONF_AUTO_WAKE = 'auto_wake'
DEFAULT_DEVICE_NAME = '360 S8 robot vacuum'


def device_info():
    """Shared device for every entity. Rename it in HA (Settings → Devices → ✏️); HA keeps
    that as name_by_user, which overrides this default and survives restarts."""
    from homeassistant.helpers.device_registry import DeviceInfo
    return DeviceInfo(identifiers={(DOMAIN, '360_s8')}, name=DEFAULT_DEVICE_NAME,
                      manufacturer='360', model='S8')
PLATFORMS = ['sensor','camera','select','binary_sensor','vacuum','switch','number','button']
CONFIG_SCHEMA = vol.Schema({
    DOMAIN: vol.Schema({vol.Required(CONF_HOST): cv.string, vol.Required(CONF_TOKEN): cv.string})
}, extra=vol.ALLOW_EXTRA)
_LOGGER=logging.getLogger(__name__)

class S8Coordinator(DataUpdateCoordinator):
    def __init__(self,hass,host,token,auto_wake=False,port=None):
        super().__init__(hass,_LOGGER,name='360 S8 local',update_interval=timedelta(seconds=15))
        self.base=base_url(host,port)
        self.headers={'Authorization':'Bearer '+token}
        self.auto_wake=auto_wake
    async def get(self,path,as_bytes=False,timeout=10):
        session=async_get_clientsession(self.hass)
        async with session.get(self.base+path,headers=self.headers,timeout=aiohttp.ClientTimeout(total=timeout)) as response:
            response.raise_for_status()
            return await response.read() if as_bytes else await response.json()
    async def post(self,path,body=None,timeout=15):
        # Commands/schedule/zone writes may wake a dormant robot first (~20-75 s).
        if self.auto_wake and isinstance(body,dict) and wants_auto_wake(path):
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
            # One call for both views: `stories` = what HA offers by default (bridge-classified
            # visible maps), `all_stories` = everything incl. hidden (services match against it).
            all_stories=await self.get('/api/stories?all=1')
            stories=[s for s in all_stories if s.get('visible',True)]
            alerts=await self.get('/api/alerts?limit=10')
            history=await self.get('/api/history?limit=10')
            try: events=await self.get('/api/events?limit=25')
            except aiohttp.ClientResponseError: events=[]
            try: zones=await self.get('/api/zones')
            except aiohttp.ClientResponseError: zones=None  # no map yet
            try: rooms=await self.get('/api/rooms/settings')
            except aiohttp.ClientResponseError: rooms=None  # no map yet / older bridge
            return {'status':status,'materials':materials,'maps':maps,'stories':stories,'alerts':alerts,
                    'all_stories':all_stories,
                    'history':history,'zones':zones,'events':events,'rooms':rooms}
        except (aiohttp.ClientError,TimeoutError,ValueError) as exc:
            raise UpdateFailed(f'local bridge unavailable: {exc}') from exc

async def async_setup(hass,config):
    if DOMAIN in config:
        _LOGGER.warning('The `s8_local:` block in configuration.yaml is deprecated and ignored '
                        'once the integration is set up in the UI (add-on discovery); remove it.')
        hass.async_create_task(hass.config_entries.flow.async_init(
            DOMAIN,context={'source':SOURCE_IMPORT},data=dict(config[DOMAIN])))
    return True

async def async_setup_entry(hass,entry):
    coordinator=S8Coordinator(hass,entry.data[CONF_HOST],entry.data[CONF_TOKEN],
                              auto_wake=entry.options.get(CONF_AUTO_WAKE,False),
                              port=entry_port(entry.data))
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN,{})[entry.entry_id]=coordinator
    from .schedule import ScheduleCoordinator
    sched=ScheduleCoordinator(hass,coordinator)
    await sched.async_refresh()  # don't fail setup if the robot is briefly offline
    hass.data[DOMAIN][f'{entry.entry_id}_schedule']=sched
    await hass.config_entries.async_forward_entry_setups(entry,PLATFORMS)
    entry.async_create_background_task(hass,_alert_listener(hass,coordinator),f'{DOMAIN}_alerts')
    _register_services(hass)
    from .card import async_setup_card
    await async_setup_card(hass)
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

    # ---- zones ----
    def _bridge():
        for k,v in hass.data[DOMAIN].items():
            if not k.endswith('_schedule'): return v
        raise HomeAssistantError('360 S8 not set up')

    async def _zone(path,body):
        try:
            r=await _bridge().post(path,body,timeout=60)
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8 zones: {exc.message}') from exc
        await _bridge().async_request_refresh()
        return r

    async def add_zone(call):
        b={'type':call.data['type']}
        if 'rect' in call.data: b['rect']=call.data['rect']
        if 'points' in call.data: b['points']=call.data['points']
        await _zone('/api/zones/add',b)
    async def delete_zone(call): await _zone(f"/api/zones/{call.data['zone_id']}/delete",{})
    async def undo_zones(call):
        snap=call.data.get('snapshot')
        if snap is None:
            snaps=((_bridge().data or {}).get('zones') or {}).get('snapshots') or []
            if not snaps: raise HomeAssistantError('no zone changes to undo')
            snap=snaps[0]['id']
        await _zone(f'/api/zones/restore/{snap}',{})

    coord=vol.All(vol.Coerce(int),vol.Range(min=-100000,max=100000))
    hass.services.async_register(DOMAIN,'add_zone',add_zone,schema=vol.Schema({
        vol.Required('type'):vol.In(['no_go','no_mop','wall']),
        vol.Exclusive('rect','shape'):vol.All(cv.ensure_list,[coord],vol.Length(min=4,max=4)),
        vol.Exclusive('points','shape'):vol.All(cv.ensure_list,[vol.All(cv.ensure_list,[coord],vol.Length(min=2,max=2))])}))
    hass.services.async_register(DOMAIN,'delete_zone',delete_zone,schema=vol.Schema({
        vol.Required('zone_id'):vol.All(vol.Coerce(int),vol.Range(min=0))}))
    hass.services.async_register(DOMAIN,'undo_zone_change',undo_zones,schema=vol.Schema({
        vol.Optional('snapshot'):vol.All(vol.Coerce(int),vol.Range(min=1))}))

    # ---- saved-map names (kept in the bridge; 360's cloud names are not visible locally) ----
    async def rename_map(call):
        stories=(_bridge().data or {}).get('stories') or []
        target=call.data.get('map')
        match=[s for s in stories if target in (s['story_id'], s['name'])] if target else \
              [s for s in stories if s.get('active')]
        if len(match)!=1: raise HomeAssistantError(f'no single saved map matches {target!r}')
        try:
            await _bridge().post(f"/api/stories/{match[0]['story_id']}/name",{'name':call.data['name']})
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8: {exc.message}') from exc
        await _bridge().async_request_refresh()
    hass.services.async_register(DOMAIN,'rename_map',rename_map,schema=vol.Schema({
        vol.Optional('map'):cv.string, vol.Required('name'):vol.All(cv.string,vol.Length(min=1,max=64))}))

    # ---- pinned "home" maps and hiding stale maps (bridge metadata only) ----
    def _match_map(target):
        """Find one saved map by id or name (hidden ones too); empty = the map in use."""
        data=_bridge().data or {}
        stories=data.get('all_stories') or data.get('stories') or []
        match=find_map(stories,target)
        if len(match)!=1: raise HomeAssistantError(f'no single saved map matches {target!r}')
        return match[0]['story_id']

    async def _story_post(path,body=None,timeout=15):
        try:
            r=await _bridge().post(path,body or {},timeout=timeout)
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8: {exc.message}') from exc
        await _bridge().async_request_refresh()
        return r

    async def pin_map(call):
        sid=_match_map(call.data.get('map'))
        await _story_post(f"/api/stories/{sid}/{'unpin' if call.data.get('unpin') else 'pin'}")
    async def hide_map(call):
        sid=_match_map(call.data.get('map'))
        await _story_post(f"/api/stories/{sid}/{'unhide' if call.data.get('unhide') else 'hide'}")
    async def restore_pinned_map(call):
        body={'story_id':_match_map(call.data['map'])} if call.data.get('map') else {}
        await _story_post('/api/stories/pinned/restore',body)

    hass.services.async_register(DOMAIN,'pin_map',pin_map,schema=vol.Schema({
        vol.Optional('map'):cv.string, vol.Optional('unpin',default=False):cv.boolean}))
    hass.services.async_register(DOMAIN,'hide_map',hide_map,schema=vol.Schema({
        vol.Required('map'):vol.All(cv.string,vol.Length(min=1)), vol.Optional('unhide',default=False):cv.boolean}))
    hass.services.async_register(DOMAIN,'restore_pinned_map',restore_pinned_map,schema=vol.Schema({
        vol.Optional('map'):cv.string}))

    # ---- rooms (local): names + per-room settings served to the robot by the bridge ----
    def _room_id(call):
        """`room` is a room id or its current name (as shown by vacuum segments)."""
        target=str(call.data['room']).strip()
        if target.isdigit(): return int(target)
        rooms=((_bridge().data or {}).get('rooms') or {}).get('rooms') or []
        match=[r for r in rooms if r['name'].casefold()==target.casefold()]
        if len(match)!=1: raise HomeAssistantError(f'no single room named {target!r}')
        return match[0]['id']

    async def _room(rid,body):
        try:
            r=await _bridge().post(f'/api/rooms/{rid}',body,timeout=90)
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8 rooms: {exc.message}') from exc
        await _bridge().async_request_refresh()
        return r

    async def rename_room(call):
        await _room(_room_id(call),{'name':call.data['name']})
    async def set_room(call):
        body={k:call.data[k] for k in ('suction','water','passes','name') if k in call.data}
        if not body: raise HomeAssistantError('give suction, water and/or passes')
        await _room(_room_id(call),body)
    async def undo_room_change(call):
        snap=call.data.get('snapshot')
        try:
            await _bridge().post('/api/rooms/restore'+(f'/{snap}' if snap else ''),{},timeout=90)
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8 rooms: {exc.message}') from exc
        await _bridge().async_request_refresh()

    room=vol.Any(vol.All(vol.Coerce(int),vol.Range(min=0,max=63)),cv.string)
    hass.services.async_register(DOMAIN,'rename_room',rename_room,schema=vol.Schema({
        vol.Required('room'):room, vol.Required('name'):vol.All(cv.string,vol.Length(min=1,max=24))}))
    hass.services.async_register(DOMAIN,'set_room',set_room,schema=vol.Schema({
        vol.Required('room'):room,
        vol.Optional('suction'):vol.In(['quiet','auto','strong','max']),
        vol.Optional('water'):vol.All(vol.Coerce(int),vol.In([0,1,2,3])),
        vol.Optional('passes'):vol.All(vol.Coerce(int),vol.In([1,2]))}))
    hass.services.async_register(DOMAIN,'undo_room_change',undo_room_change,schema=vol.Schema({
        vol.Optional('snapshot'):vol.All(vol.Coerce(int),vol.Range(min=1))}))

    async def clean_area(call):
        rects=call.data['rects']
        if rects and not isinstance(rects[0],list): rects=[rects]  # a single [x1,y1,x2,y2]
        try:
            await _bridge().post('/api/clean_areas',{'rects':rects},timeout=90)
        except aiohttp.ClientResponseError as exc:
            raise HomeAssistantError(f'360 S8 zone clean: {exc.message}') from exc
        await _bridge().async_request_refresh()
    hass.services.async_register(DOMAIN,'clean_area',clean_area,schema=vol.Schema({
        vol.Required('rects'):vol.All(cv.ensure_list,vol.Length(min=1,max=5))}))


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
                hass.bus.async_fire(EVENT_ALERT,{k:a.get(k) for k in ('source','code','category','message','raised_at',
                                                                       'restore_target')})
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
            for s in ('add_schedule','update_schedule','delete_schedule','set_do_not_disturb',
                      'add_zone','delete_zone','undo_zone_change','rename_map','clean_area',
                      'pin_map','hide_map','restore_pinned_map',
                      'rename_room','set_room','undo_room_change'):
                hass.services.async_remove(DOMAIN,s)
    return ok
