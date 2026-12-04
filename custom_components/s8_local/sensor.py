"""S8 read-only sensors; robot commands are intentionally absent."""
from homeassistant.components.sensor import SensorEntity,SensorEntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.entity import DeviceInfo
from . import DOMAIN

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
        self._attr_device_info=DeviceInfo(identifiers={(DOMAIN,'360_s8')},name='360 S8 robot vacuum',manufacturer='360')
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
        self._attr_device_info=DeviceInfo(identifiers={(DOMAIN,'360_s8')},name='360 S8 robot vacuum',manufacturer='360')
    @property
    def native_value(self): return self.coordinator.data['materials'].get(self.name_key,{}).get('remaining_percent')
    @property
    def extra_state_attributes(self):
        m=self.coordinator.data['materials'].get(self.name_key,{})
        return {'local_reset_baseline':m.get('local_reset_baseline'),
                'robot_consumed':m.get('robot_consumed'),'total':m.get('total')}

async def async_setup_entry(hass,entry,async_add_entities):
    coord=hass.data[DOMAIN][entry.entry_id]
    async_add_entities([S8Sensor(coord,*args) for args in FIELDS]+[
        MaterialSensor(coord,name) for name in ('filter','mainBrush','sideBrush','sensor')])
