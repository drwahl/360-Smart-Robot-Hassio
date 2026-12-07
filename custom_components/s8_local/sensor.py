"""S8 sensors (status, consumables, multi-story map, last clean)."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfArea, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.typing import StateType
from .coordinator import S8ConfigEntry, S8Coordinator
from .entity import S8Entity

PARALLEL_UPDATES = 0  # read-only; the coordinator polls

# unique_id key, translation_key (name in strings.json), status field,
# (device class, state class, native unit, suggested display unit)
Measure = tuple[SensorDeviceClass, SensorStateClass, str, str | None]
FIELDS: list[tuple[str, str, str, Measure | None]] = [
 ('battery','battery','elec',
  (SensorDeviceClass.BATTERY,SensorStateClass.MEASUREMENT,PERCENTAGE,None)),
 ('mode','mode','mode',None),
 ('suction','suction','windPower',None),
 ('water','water_level','water',None),
 # cleanTime/cleanArea: the robot's counters for the current/last run (seconds, m²).
 ('clean_time','current_clean_time','cleanTime',
  (SensorDeviceClass.DURATION,SensorStateClass.MEASUREMENT,UnitOfTime.SECONDS,UnitOfTime.MINUTES)),
 ('clean_area','current_clean_area','cleanArea',
  (SensorDeviceClass.AREA,SensorStateClass.MEASUREMENT,UnitOfArea.SQUARE_METERS,None)),
 ('last_error','error_state','errorState',None),
 ('active_floor','active_multi_story_map','active_story',None),
 ('saved_floors','saved_map_count','stories',None),
 ('robot_online','robot_connected','robot_connected',None),
]
# Consumable key (bridge /api/materials, unique_id) -> translation_key. The English names
# keep the old object ids (..._mainbrush_remaining, not ..._main_brush_remaining).
# Raw/technical values: diagnostic. The vacuum entity already shows activity and fan speed.
DIAGNOSTIC = {'mode','suction','water','last_error','saved_floors','robot_online'}
# Rarely used (the vacuum's fan_speed attribute / the select's options cover them): disabled
# for new installs; existing installs keep their current enabled state.
DISABLED_BY_DEFAULT = {'suction','water','saved_floors'}
MATERIALS = {'filter':'filter_remaining','mainBrush':'main_brush_remaining',
             'sideBrush':'side_brush_remaining','sensor':'sensor_remaining'}

class S8Sensor(S8Entity[S8Coordinator],SensorEntity):
    def __init__(self, coordinator: S8Coordinator, key: str, translation_key: str, field: str,
                 measure: Measure | None) -> None:
        super().__init__(coordinator)
        self.key=key;self.field=field
        self._attr_unique_id=f'360_s8_{key}'
        self._attr_translation_key=translation_key
        if measure:
            (self._attr_device_class,self._attr_state_class,self._attr_native_unit_of_measurement,
             suggested)=measure
            if suggested: self._attr_suggested_unit_of_measurement=suggested
        if key in DIAGNOSTIC: self._attr_entity_category=EntityCategory.DIAGNOSTIC
        if key in DISABLED_BY_DEFAULT: self._attr_entity_registry_enabled_default=False
    @property
    def native_value(self) -> StateType:
        d=self.coordinator.data
        v: Any
        if self.key=='active_floor':
            v=next((s['name'] for s in d.get('stories') or [] if s.get('active')),
                   d['status'].get('active_story'))
        elif self.key=='saved_floors': return len(d.get('stories') or [])
        elif self.key=='robot_online': v=d['status']['link'].get('robot_connected',False)
        else: v=d['status']['status'].get(self.field)
        if isinstance(v,(list,dict)): return str(v)
        state: StateType = v
        return state

class MaterialSensor(S8Entity[S8Coordinator],SensorEntity):
    def __init__(self, coordinator: S8Coordinator, name: str) -> None:
        super().__init__(coordinator)
        self.name_key=name
        self._attr_unique_id=f'360_s8_{name}_remaining'
        self._attr_translation_key=MATERIALS[name]
        self._attr_native_unit_of_measurement=PERCENTAGE
        self._attr_state_class=SensorStateClass.MEASUREMENT
    @property
    def native_value(self) -> StateType:
        value: StateType = self.coordinator.data['materials'].get(self.name_key,{}).get('remaining_percent')
        return value
    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        m=self.coordinator.data['materials'].get(self.name_key,{})
        return {'local_reset_baseline':m.get('local_reset_baseline'),
                'robot_consumed':m.get('robot_consumed'),'total':m.get('total')}

async def async_setup_entry(hass: HomeAssistant, entry: S8ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coord=entry.runtime_data.coordinator
    _rename_legacy_entity_ids(hass)
    entities: list[Entity] = [S8Sensor(coord,*args) for args in FIELDS]
    entities += [MaterialSensor(coord,name) for name in MATERIALS]
    entities += [LastClean(coord), Zones(coord), Events(coord)]
    async_add_entities(entities)


class Events(S8Entity[S8Coordinator],SensorEntity):
    """Latest robot event (mode/map changes, notices, commands from HA or the 360 app).
    The last 25 are in the `events` attribute; the bridge keeps 30 days at /api/events."""
    _attr_translation_key='last_event'
    _attr_entity_category=EntityCategory.DIAGNOSTIC
    _attr_unique_id='360_s8_last_event'
    def _ev(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = self.coordinator.data.get('events') or []
        return events
    @property
    def native_value(self) -> str | None:
        ev=self._ev()
        return str(ev[0]['summary'])[:250] if ev else None
    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {'events':[{'time':e['time'],'kind':e['kind'],'source':e['source'],'summary':e['summary']}
                          for e in self._ev()]}


class Zones(S8Entity[S8Coordinator],SensorEntity):
    """Number of no-go zones / mop-only zones / virtual walls; the list (with ids for
    s8_local.delete_zone) and recent undo snapshots are attributes."""
    _attr_translation_key='restricted_zones'
    _attr_entity_category=EntityCategory.DIAGNOSTIC
    _attr_unique_id='360_s8_zones'
    def _z(self) -> dict[str, Any]:
        zones: dict[str, Any] = self.coordinator.data.get('zones') or {}
        return zones
    @property
    def native_value(self) -> int: return len(self._z().get('zones') or [])
    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        z=self._z()
        return {'zones':z.get('zones') or [],'undo_snapshots':z.get('snapshots') or [],
                'units':'millimetres, robot map coordinates'}


def _rename_legacy_entity_ids(hass: HomeAssistant) -> None:
    """Entity IDs created before the 'multi-story map' naming; rename them once."""
    reg=er.async_get(hass)
    for old,new in (('sensor.360_s8_robot_vacuum_active_map','sensor.360_s8_robot_vacuum_active_multi_story_map'),
                    ('sensor.360_s8_robot_vacuum_saved_floor_count','sensor.360_s8_robot_vacuum_saved_map_count')):
        if reg.async_get(old) and not reg.async_get(new):
            reg.async_update_entity(old,new_entity_id=new)


class LastClean(S8Entity[S8Coordinator],SensorEntity):
    """Most recent cleaning run recorded by the bridge (local history)."""
    _attr_translation_key='last_clean'
    _attr_unique_id='360_s8_last_clean'
    _attr_device_class=SensorDeviceClass.TIMESTAMP
    def _runs(self) -> list[dict[str, Any]]:
        runs: list[dict[str, Any]] = self.coordinator.data.get('history') or []
        return runs
    @property
    def native_value(self) -> datetime | None:
        runs=self._runs()
        return datetime.fromtimestamp(runs[0]['started_at'],UTC) if runs else None
    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        def fmt(r: dict[str, Any]) -> dict[str, Any]:
            return {'started_at':r['started_at'],'ended_at':r['ended_at'],'mode':r['mode'],
                    'ended_as':r.get('end_mode'),'area_m2':r['area'],
                    'duration_min':round(r['duration']/60,1) if r['duration'] else None}
        runs=self._runs()
        return {'in_progress':bool(runs and runs[0]['ended_at'] is None),'recent_runs':[fmt(r) for r in runs]}
