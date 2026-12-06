"""S8 sensors (status, consumables, multi-story map, last clean)."""
from homeassistant.components.sensor import SensorEntity,SensorEntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from . import DOMAIN, device_info

FIELDS = [
 ('battery','Battery','elec','%'),
 ('mode','Mode','mode',None),
 ('suction','Suction','windPower',None),
 ('water','Water level','water',None),
 ('clean_time','Current clean time','cleanTime',None),
 ('clean_area','Current clean area','cleanArea',None),
 ('last_error','Error state','errorState',None),
 ('active_floor','Active multi-story map','active_story',None),
 ('saved_floors','Saved map count','stories',None),
 ('robot_online','Robot connected','robot_connected',None),
]

class S8Sensor(CoordinatorEntity,SensorEntity):
    _attr_has_entity_name=True
    def __init__(self,coordinator,key,name,field,unit):
        super().__init__(coordinator)
        self.key=key;self.field=field
        self._attr_unique_id=f'360_s8_{key}'
        self._attr_name=name
        self._attr_native_unit_of_measurement=unit
        self._attr_device_info=device_info()
        if key=='battery': self._attr_device_class='battery'
    @property
    def native_value(self):
        d=self.coordinator.data
        if self.key=='active_floor':
            return next((s['name'] for s in d.get('stories') or [] if s.get('active')),
                        d['status'].get('active_story'))
        if self.key=='saved_floors': return len(d.get('stories') or [])
        if self.key=='robot_online': return d['status']['link'].get('robot_connected',False)
        v=d['status']['status'].get(self.field)
        if isinstance(v,(list,dict)): return str(v)
        return v

class MaterialSensor(CoordinatorEntity,SensorEntity):
    _attr_has_entity_name=True
    def __init__(self,coordinator,name):
        super().__init__(coordinator)
        self.name_key=name
        self._attr_unique_id=f'360_s8_{name}_remaining'
        self._attr_name=f'{name} remaining'
        self._attr_native_unit_of_measurement='%'
        self._attr_device_info=device_info()
    @property
    def native_value(self): return self.coordinator.data['materials'].get(self.name_key,{}).get('remaining_percent')
    @property
    def extra_state_attributes(self):
        m=self.coordinator.data['materials'].get(self.name_key,{})
        return {'local_reset_baseline':m.get('local_reset_baseline'),
                'robot_consumed':m.get('robot_consumed'),'total':m.get('total')}

async def async_setup_entry(hass,entry,async_add_entities):
    coord=hass.data[DOMAIN][entry.entry_id]
    _rename_legacy_entity_ids(hass)
    async_add_entities([S8Sensor(coord,*args) for args in FIELDS]+[
        MaterialSensor(coord,name) for name in ('filter','mainBrush','sideBrush','sensor')]+
        [LastClean(coord), Zones(coord), Events(coord)])


class Events(CoordinatorEntity,SensorEntity):
    """Latest robot event (mode/map changes, notices, commands from HA or the 360 app).
    The last 25 are in the `events` attribute; the bridge keeps 30 days at /api/events."""
    _attr_has_entity_name=True
    _attr_name='Last event'
    _attr_unique_id='360_s8_last_event'
    _attr_icon='mdi:text-box-search-outline'
    def __init__(self,coordinator):
        super().__init__(coordinator)
        self._attr_device_info=device_info()
    def _ev(self): return self.coordinator.data.get('events') or []
    @property
    def native_value(self):
        ev=self._ev()
        return ev[0]['summary'][:250] if ev else None
    @property
    def extra_state_attributes(self):
        return {'events':[{'time':e['time'],'kind':e['kind'],'source':e['source'],'summary':e['summary']}
                          for e in self._ev()]}


class Zones(CoordinatorEntity,SensorEntity):
    """Number of no-go zones / mop-only zones / virtual walls; the list (with ids for
    s8_local.delete_zone) and recent undo snapshots are attributes."""
    _attr_has_entity_name=True
    _attr_name='Restricted zones'
    _attr_unique_id='360_s8_zones'
    _attr_icon='mdi:vector-square-remove'
    def __init__(self,coordinator):
        super().__init__(coordinator)
        self._attr_device_info=device_info()
    def _z(self): return self.coordinator.data.get('zones') or {}
    @property
    def native_value(self): return len(self._z().get('zones') or [])
    @property
    def extra_state_attributes(self):
        z=self._z()
        return {'zones':z.get('zones') or [],'undo_snapshots':z.get('snapshots') or [],
                'units':'millimetres, robot map coordinates'}


def _rename_legacy_entity_ids(hass):
    """Entity IDs created before the 'multi-story map' naming; rename them once."""
    from homeassistant.helpers import entity_registry as er
    reg=er.async_get(hass)
    for old,new in (('sensor.360_s8_robot_vacuum_active_map','sensor.360_s8_robot_vacuum_active_multi_story_map'),
                    ('sensor.360_s8_robot_vacuum_saved_floor_count','sensor.360_s8_robot_vacuum_saved_map_count')):
        if reg.async_get(old) and not reg.async_get(new):
            reg.async_update_entity(old,new_entity_id=new)


class LastClean(CoordinatorEntity,SensorEntity):
    """Most recent cleaning run recorded by the bridge (local history)."""
    _attr_has_entity_name=True
    _attr_name='Last clean'
    _attr_unique_id='360_s8_last_clean'
    _attr_device_class='timestamp'
    _attr_icon='mdi:history'
    def __init__(self,coordinator):
        super().__init__(coordinator)
        self._attr_device_info=device_info()
    def _runs(self): return self.coordinator.data.get('history') or []
    @property
    def native_value(self):
        from datetime import datetime,timezone
        runs=self._runs()
        return datetime.fromtimestamp(runs[0]['started_at'],timezone.utc) if runs else None
    @property
    def extra_state_attributes(self):
        def fmt(r):
            return {'started_at':r['started_at'],'ended_at':r['ended_at'],'mode':r['mode'],
                    'ended_as':r.get('end_mode'),'area_m2':r['area'],
                    'duration_min':round(r['duration']/60,1) if r['duration'] else None}
        runs=self._runs()
        return {'in_progress':bool(runs and runs[0]['ended_at'] is None),'recent_runs':[fmt(r) for r in runs]}
