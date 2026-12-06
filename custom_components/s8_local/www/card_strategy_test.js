// Tests for the dashboard strategy (s8-dashboard-strategy.js) with a fake hass.
const assert = require('assert');
global.HTMLElement = class {};
const defined = {};
global.customElements = { get: (n) => defined[n], define: (n, c) => { defined[n] = c; } };
global.window = {};
const { guessKey } = require('./s8-dashboard-strategy.js');
const S = defined['ll-strategy-dashboard-s8-local'];
assert.ok(S, 'element defined');
assert.strictEqual(window.customStrategies[0].type, 's8-local');
assert.strictEqual(window.customStrategies[0].strategyType, 'dashboard');

// Entity ids deliberately don't follow the default naming: matching must use unique_ids.
const reg = (eid, uid, dev = 'devA', extra = {}) => ({ entity_id: eid, unique_id: uid, platform: 's8_local', device_id: dev, ...extra });
const A = [
  reg('vacuum.robbie', '360_s8_vacuum'),
  reg('binary_sensor.robbie_trouble', '360_s8_problem'),
  reg('binary_sensor.robbie_asleep', '360_s8_asleep'),
  reg('sensor.robbie_juice', '360_s8_battery'),
  reg('sensor.robbie_mode', '360_s8_mode'),
  reg('sensor.robbie_err', '360_s8_last_error'),
  reg('sensor.robbie_link', '360_s8_robot_online'),
  reg('sensor.robbie_events', '360_s8_last_event'),
  reg('sensor.robbie_last_run', '360_s8_last_clean'),
  reg('sensor.robbie_area', '360_s8_clean_area'),
  reg('sensor.robbie_time', '360_s8_clean_time'),
  reg('sensor.robbie_zones', '360_s8_zones'),
  reg('select.robbie_floor', '360_s8_multi_story_map'),
  reg('sensor.f', '360_s8_filter_remaining'),
  reg('sensor.mb', '360_s8_mainBrush_remaining'),
  reg('sensor.sb', '360_s8_sideBrush_remaining'),
  reg('sensor.se', '360_s8_sensor_remaining'),
  reg('button.rf', '360_s8_button_reset_filter'),
  reg('button.rmb', '360_s8_button_reset_mainBrush'),
  reg('button.rsb', '360_s8_button_reset_sideBrush'),
  reg('button.rse', '360_s8_button_reset_sensor'),
  reg('button.spot', '360_s8_button_spot_clean'),
  reg('button.edge', '360_s8_button_edge_clean'),
  reg('button.find', '360_s8_button_find'),
  reg('button.reboot', '360_s8_button_reboot'),
  reg('switch.boost', '360_s8_setting_auto_boost'),
  reg('switch.wake', '360_s8_auto_wake'),
  reg('switch.led', '360_s8_setting_led'),
  reg('number.vol', '360_s8_setting_volume'),
  reg('switch.s2', '360_s8_schedule_b2'),
  reg('switch.s1', '360_s8_schedule_a1'),
  reg('switch.dnd', '360_s8_do_not_disturb'),
  reg('switch.disabled_one', '360_s8_schedule_zz', 'devA', { disabled_by: 'user' }),
  reg('light.other', 'whatever', 'devA', { platform: 'hue' }),
];
const B = [reg('vacuum.second', '360_s8_vacuum', 'devB'), reg('sensor.second_battery', '360_s8_battery', 'devB')];
const states = {};
for (const e of A.concat(B)) states[e.entity_id] = { state: 'on' };
for (const id of ['button.spot', 'button.edge', 'button.reboot', 'switch.led', 'number.vol']) states[id] = { state: 'unavailable' };
const hass = (registry) => ({
  states,
  devices: { devA: { name: '360 S8 robot vacuum', name_by_user: 'Robbie' }, devB: { name: 'Second S8' } },
  entities: Object.fromEntries(A.concat(B).filter((e) => e.platform === 's8_local')
    .map((e) => [e.entity_id, { entity_id: e.entity_id, platform: e.platform, device_id: e.device_id }])),
  callWS: async (m) => {
    if (m.type === 'config/entity_registry/list' && registry) return registry;
    throw new Error('unauthorized');
  },
});
const ids = (o) => JSON.stringify(o).match(/"(entity|entity_id)":"[^"]+"/g).map((s) => s.split('"')[3]);
const flat = (o) => JSON.stringify(o);

(async () => {
  assert.deepStrictEqual(S.getCreateSuggestions(hass(A)), { title: 'Robbie', icon: 'mdi:robot-vacuum' });
  assert.deepStrictEqual(S.getCreateSuggestions({ entities: {} }), { title: '360 S8', icon: 'mdi:robot-vacuum' });

  const cfg = await S.generate({ type: 'custom:s8-local' }, hass(A.concat(B)));
  const all = ids(cfg);
  assert.strictEqual(cfg.title, 'Robbie');
  assert.strictEqual(cfg.views.length, 2);
  assert.strictEqual(cfg.views[0].type, 'sections');
  for (const id of ['vacuum.robbie', 'sensor.robbie_juice', 'binary_sensor.robbie_trouble', 'sensor.robbie_link',
    'select.robbie_floor', 'sensor.f', 'sensor.se', 'button.rf', 'button.rse', 'switch.s1', 'switch.s2',
    'switch.dnd', 'switch.boost', 'switch.wake', 'button.find']) assert.ok(all.includes(id), `has ${id}`);
  for (const id of ['button.spot', 'button.edge', 'button.reboot', 'switch.led', 'number.vol',
    'switch.disabled_one', 'light.other', 'vacuum.second']) assert.ok(!all.includes(id), `no ${id}`);
  // banners reference the problem / connection sensors; templates use the error + event sensors
  const s = flat(cfg);
  assert.match(s, /binary_sensor.robbie_trouble","state":"on"/);
  assert.match(s, /sensor.robbie_link","state_not":"True"/);
  assert.match(s, /states\('sensor.robbie_err'\)/);
  assert.match(s, /custom:s8-map-card/);
  assert.match(s, /"perform_action":"button.press","target":\{"entity_id":"button.rf"\},"confirmation"/);
  // schedules sorted, DND last
  const sched = cfg.views[0].sections[2].cards[1].entities.map((e) => e.entity);
  assert.deepStrictEqual(sched, ['switch.s1', 'switch.s2', 'switch.dnd']);

  // unverified entities appear once available
  states['switch.led'] = { state: 'off' }; states['button.spot'] = { state: 'unknown' };
  const cfg2 = ids(await S.generate({}, hass(A)));
  assert.ok(cfg2.includes('switch.led') && cfg2.includes('button.spot') && !cfg2.includes('number.vol'));

  // multi-device: pick device B
  const cb = await S.generate({ device_id: 'devB' }, hass(A.concat(B)));
  assert.strictEqual(cb.title, 'Second S8');
  assert.deepStrictEqual([...new Set(ids(cb))].sort(), ['sensor.second_battery', 'vacuum.second']);
  // unknown device -> explanatory message, not a throw
  const bad = await S.generate({ device_id: 'nope' }, hass(A));
  assert.match(flat(bad), /nope.*devA/);
  // nothing installed
  assert.match(flat(await S.generate({}, { states: {}, entities: {}, devices: {}, callWS: async () => [] })), /No \*\*360 S8 Local/);

  // non-admin fallback: registry list refused -> hass.entities + entity_id suffixes (default ids)
  const def = (eid) => ({ entity_id: eid, platform: 's8_local', device_id: 'devA' });
  const names = ['vacuum.360_s8_robot_vacuum', 'sensor.360_s8_robot_vacuum_battery',
    'binary_sensor.360_s8_robot_vacuum_problem', 'sensor.360_s8_robot_vacuum_sidebrush_remaining',
    'sensor.360_s8_robot_vacuum_sensor_remaining', 'switch.360_s8_robot_vacuum_schedule_09_00_daily',
    'switch.360_s8_robot_vacuum_do_not_disturb_20_00_08_00', 'button.360_s8_robot_vacuum_reset_sensors_counter'];
  const h = { states: Object.fromEntries(names.map((n) => [n, { state: 'on' }])), devices: { devA: { name: 'X' } },
    entities: Object.fromEntries(names.map((n) => [n, def(n)])), callWS: async () => { throw new Error('no'); } };
  const fb = await S.generate({}, h);
  assert.deepStrictEqual(names.filter((n) => !ids(fb).includes(n)), []);
  assert.strictEqual(guessKey('sensor.360_s8_robot_vacuum_sensor_remaining'), 'sensor_remaining');
  assert.strictEqual(guessKey('sensor.360_s8_robot_vacuum_sidebrush_remaining'), 'sideBrush_remaining');
  assert.strictEqual(guessKey('switch.360_s8_robot_vacuum_do_not_disturb_20_00_08_00'), 'do_not_disturb');
  console.log('dashboard strategy tests: OK');
})().catch((e) => { console.error(e); process.exit(1); });
