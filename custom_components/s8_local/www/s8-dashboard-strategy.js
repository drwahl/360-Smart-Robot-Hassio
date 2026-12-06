/*
 * 360 S8 robot vacuum dashboard (s8_local integration): a Lovelace dashboard strategy.
 *
 * HA 2026.5+: Settings → Dashboards → Add dashboard → Community dashboards → "360 S8 robot vacuum".
 * YAML (any dashboard in YAML / raw config editor):
 *
 *   strategy:
 *     type: custom:s8-local
 *     device_id: 0123abcd...   # optional; default: the first 360 S8 device
 *
 * Entities are found through the entity registry (platform s8_local, matched by unique_id),
 * never by entity_id, so renamed devices/entities keep working. "Take control" in the
 * dashboard menu turns the generated layout into an editable dashboard.
 *
 * Unverified features (spot/edge clean, find, restart, voice volume, LED and the other
 * unverified settings) only appear when their entity is not 'unavailable', i.e. when the
 * bridge runs with S8_ENABLE_UNVERIFIED=true. The layout is regenerated when the entity or
 * device registry changes; reload the page after toggling unverified features.
 */
(() => {
  const PLATFORM = 's8_local';
  const UID_PREFIX = '360_s8_';

  // key (unique_id without the 360_s8_ prefix) -> [domain, entity_id suffix used only when
  // the full registry (with unique_ids) is not readable and we fall back to hass.entities].
  const CATALOG = {
    vacuum: ['vacuum', ''],
    map: ['camera', '_map'],
    problem: ['binary_sensor', '_problem'],
    asleep: ['binary_sensor', '_asleep'],
    battery: ['sensor', '_battery'],
    mode: ['sensor', '_mode'],
    clean_time: ['sensor', '_current_clean_time'],
    clean_area: ['sensor', '_current_clean_area'],
    last_error: ['sensor', '_error_state'],
    robot_online: ['sensor', '_robot_connected'],
    filter_remaining: ['sensor', '_filter_remaining'],
    mainBrush_remaining: ['sensor', '_mainbrush_remaining'],
    sideBrush_remaining: ['sensor', '_sidebrush_remaining'],
    sensor_remaining: ['sensor', '_sensor_remaining'],
    last_event: ['sensor', '_last_event'],
    zones: ['sensor', '_restricted_zones'],
    last_clean: ['sensor', '_last_clean'],
    multi_story_map: ['select', '_multi_story_map'],
    setting_auto_boost: ['switch', '_carpet_boost'],
    auto_wake: ['switch', '_auto_wake'],
    setting_led: ['switch', '_status_led'],
    setting_soft_along_wall: ['switch', '_gentle_edge_cleaning'],
    setting_carpet_depth_clean: ['switch', '_carpet_deep_clean'],
    setting_carpet_auto_recognize: ['switch', '_carpet_recognition'],
    setting_kitchen_last: ['switch', '_clean_kitchen_bathroom_last'],
    setting_hallway_double: ['switch', '_clean_hallways_twice'],
    setting_volume: ['number', '_voice_volume'],
    do_not_disturb: ['switch', '_do_not_disturb'],
    button_reset_filter: ['button', '_reset_filter_counter'],
    button_reset_mainBrush: ['button', '_reset_main_brush_counter'],
    button_reset_sideBrush: ['button', '_reset_side_brush_counter'],
    button_reset_sensor: ['button', '_reset_sensors_counter'],
    button_edge_clean: ['button', '_edge_clean'],
    button_spot_clean: ['button', '_spot_clean'],
    button_find: ['button', '_find_robot'],
    button_reboot: ['button', '_restart_robot'],
  };

  const CONSUMABLES = [
    ['filter', 'Filter'], ['mainBrush', 'Main brush'], ['sideBrush', 'Side brush'], ['sensor', 'Sensors']];
  const UNVERIFIED_SETTINGS = ['setting_led', 'setting_soft_along_wall', 'setting_carpet_depth_clean',
    'setting_carpet_auto_recognize', 'setting_kitchen_last', 'setting_hallway_double', 'setting_volume'];
  const UNVERIFIED_ACTIONS = [
    ['button_spot_clean', 'Spot clean'], ['button_edge_clean', 'Edge clean'],
    ['button_find', 'Find robot'], ['button_reboot', 'Restart robot', 'Restart the robot?']];

  const DOM = (eid) => eid.split('.')[0];
  const OBJ = (eid) => eid.split('.').slice(1).join('.');

  /** Best-effort key for a display-registry entry (no unique_id available). */
  function guessKey(eid) {
    const d = DOM(eid), o = OBJ(eid);
    if (d === 'switch' && /(^|_)schedule_/.test(o)) return 'schedule_' + o.replace(/^.*?schedule_/, '');
    if (d === 'switch' && /do_not_disturb/.test(o)) return 'do_not_disturb';
    let best = null;
    for (const [key, [dom, suffix]] of Object.entries(CATALOG)) {
      if (dom !== d) continue;
      if (suffix === '' || o.endsWith(suffix)) {
        if (!best || suffix.length > CATALOG[best][1].length) best = key;
      }
    }
    return best;
  }

  /** s8_local registry entries as [{entity_id, key, device_id}]. */
  async function loadEntities(hass) {
    try {
      const list = await hass.callWS({ type: 'config/entity_registry/list' });
      if (Array.isArray(list)) {
        return list
          .filter((e) => e.platform === PLATFORM && !e.disabled_by && typeof e.unique_id === 'string'
            && e.unique_id.startsWith(UID_PREFIX))
          .map((e) => ({ entity_id: e.entity_id, key: e.unique_id.slice(UID_PREFIX.length), device_id: e.device_id }));
      }
    } catch (err) { /* not allowed or not available: fall back to the display registry */ }
    return Object.values(hass.entities || {})
      .filter((e) => e.platform === PLATFORM)
      .map((e) => ({ entity_id: e.entity_id, key: guessKey(e.entity_id), device_id: e.device_id }))
      .filter((e) => e.key);
  }

  function devicesOf(entities) {
    const out = [];
    for (const e of entities) if (e.device_id && !out.includes(e.device_id)) out.push(e.device_id);
    return out;
  }

  function deviceName(hass, id) {
    const d = (hass.devices || {})[id];
    return (d && (d.name_by_user || d.name)) || '360 S8';
  }

  const severity = { green: 30, yellow: 10, red: 0 };

  function buildConfig(hass, name, ents) {
    const by = {};
    for (const e of ents) if (!(e.key in by)) by[e.key] = e.entity_id;
    const get = (k) => by[k];
    const live = (k) => { const id = by[k]; const s = id && hass.states && hass.states[id];
      return !!(s && s.state !== 'unavailable'); };
    const tile = (k, label, columns, extra) => (get(k)
      ? [{ type: 'tile', entity: get(k), name: label, grid_options: { columns }, ...(extra || {}) }] : []);
    const vac = get('vacuum');

    // --- Status
    const status = [{ type: 'heading', heading: name, icon: 'mdi:robot-vacuum' }];
    if (get('problem')) {
      const err = get('last_error') ? `{{ states('${get('last_error')}') }}` : 'see the problem sensor';
      const ev = get('last_event') ? ` — last event: {{ states('${get('last_event')}') }}` : '';
      status.push({ type: 'conditional', conditions: [{ condition: 'state', entity: get('problem'), state: 'on' }],
        card: { type: 'markdown', content: `### ⚠️ ${name} needs attention\n**${err}**${ev}` } });
    }
    if (get('robot_online')) {
      status.push({ type: 'conditional',
        conditions: [{ condition: 'state', entity: get('robot_online'), state_not: 'True' }],
        card: { type: 'markdown', content: '### 📡 Robot not connected to the local proxy\n'
          + 'Check the *360 S8 Local* add-on log and the router policy route.' } });
    }
    if (vac) {
      status.push({ type: 'tile', entity: vac, name, vertical: false, grid_options: { columns: 12 },
        features: [{ type: 'vacuum-commands', commands: ['start_pause', 'stop', 'return_home'] }],
        features_position: 'bottom' });
    }
    status.push(...tile('battery', 'Battery', 6), ...tile('mode', 'Mode', 6), ...tile('last_event', 'Last event', 12),
      ...tile('last_clean', 'Last clean', 6), ...tile('clean_area', 'Area (m²)', 6),
      ...tile('clean_time', 'Clean time', 6), ...tile('asleep', 'Asleep', 6));
    const actions = UNVERIFIED_ACTIONS.filter(([k]) => live(k)).map(([k, label, confirm]) => ({
      type: 'tile', entity: get(k), name: label, grid_options: { columns: 6 },
      tap_action: { action: 'perform-action', perform_action: 'button.press', target: { entity_id: get(k) },
        ...(confirm ? { confirmation: { text: confirm } } : {}) } }));
    if (actions.length) status.push({ type: 'heading', heading: 'Quick actions', heading_style: 'subtitle' }, ...actions);

    // --- Map
    const map = [{ type: 'heading', heading: 'Map', icon: 'mdi:map' },
      { type: 'custom:s8-map-card', title: '', max_height: '70vh', grid_options: { columns: 'full' } },
      ...tile('multi_story_map', 'Floor / map', 6, { features: [{ type: 'select-options' }] }),
      ...tile('zones', 'Restricted zones', 6)];

    // --- Schedule + settings
    const schedules = ents.filter((e) => e.key.startsWith('schedule_')).map((e) => e.entity_id).sort();
    if (get('do_not_disturb')) schedules.push(get('do_not_disturb'));
    const settings = [];
    if (get('setting_auto_boost')) settings.push({ entity: get('setting_auto_boost'), name: 'Carpet boost' });
    if (get('auto_wake')) settings.push({ entity: get('auto_wake'), name: 'Auto-wake (may move the robot)' });
    for (const k of UNVERIFIED_SETTINGS) if (live(k)) settings.push({ entity: get(k) });
    const sched = [{ type: 'heading', heading: 'Schedule', icon: 'mdi:calendar-clock' },
      schedules.length ? { type: 'entities', state_color: true, entities: schedules.map((entity) => ({ entity })) }
        : { type: 'markdown', content: 'No schedules on the robot yet (add one in the 360 app or with `s8_local.add_schedule`).' }];
    if (settings.length) {
      sched.push({ type: 'heading', heading: 'Settings', icon: 'mdi:cog' },
        { type: 'entities', state_color: true, entities: settings });
    }

    // --- Maintenance
    const maint = [{ type: 'heading', heading: 'Maintenance', icon: 'mdi:wrench' }];
    for (const [k, label] of CONSUMABLES) {
      const id = get(`${k}_remaining`);
      if (id) maint.push({ type: 'gauge', entity: id, name: label, min: 0, max: 100, unit: '%', needle: true,
        severity, grid_options: { columns: 6 } });
    }
    const resets = CONSUMABLES.filter(([k]) => get(`button_reset_${k}`)).map(([k, label]) => {
      const id = get(`button_reset_${k}`);
      return { entity: id, name: label, tap_action: { action: 'perform-action', perform_action: 'button.press',
        target: { entity_id: id },
        confirmation: { text: `Reset the ${label.toLowerCase()} counter? Only do this after replacing it.` } } };
    });
    if (resets.length) maint.push({ type: 'entities', title: 'After replacing a part', entities: resets });

    // --- History
    const hist = [{ type: 'heading', heading: 'History', icon: 'mdi:history' }];
    const graph = [['battery', 'Battery'], ['vacuum', 'State'], ['mode', 'Mode']]
      .filter(([k]) => get(k)).map(([k, label]) => ({ entity: get(k), name: label }));
    if (graph.length) hist.push({ type: 'history-graph', title: 'Last 24 h', hours_to_show: 24, entities: graph });
    const log = ['vacuum', 'last_event', 'problem', 'last_clean'].map(get).filter(Boolean);
    if (log.length) hist.push({ type: 'logbook', title: 'Events (3 days)', hours_to_show: 72, target: { entity_id: log } });

    return {
      title: name,
      views: [
        { title: name, path: 'robot', icon: 'mdi:robot-vacuum', type: 'sections', max_columns: 3, sections: [
          { type: 'grid', cards: status },
          { type: 'grid', column_span: 2, cards: map },
          { type: 'grid', cards: sched },
          { type: 'grid', cards: maint },
          { type: 'grid', column_span: 2, cards: hist },
        ] },
        { title: 'Map', path: 'map', icon: 'mdi:map', type: 'panel',
          cards: [{ type: 'custom:s8-map-card', title: name, max_height: '90vh' }] },
      ],
    };
  }

  function message(title, text) {
    return { title, views: [{ title, cards: [{ type: 'markdown', content: text }] }] };
  }

  class S8LocalDashboardStrategy extends HTMLElement {
    static registryDependencies = ['entities', 'devices'];

    static getCreateSuggestions(hass) {
      const e = Object.values((hass && hass.entities) || {}).find((x) => x.platform === PLATFORM && x.device_id);
      return { title: e ? deviceName(hass, e.device_id) : '360 S8', icon: 'mdi:robot-vacuum' };
    }

    static async generate(config, hass) {
      const all = await loadEntities(hass);
      if (!all.length) {
        return message('360 S8', 'No **360 S8 Local** entities found. Set up the integration first '
          + '(Settings → Devices & services → Add integration → 360 S8 Local).');
      }
      const devices = devicesOf(all);
      let dev = devices[0];
      if (config && config.device_id) {
        if (!devices.includes(config.device_id)) {
          return message('360 S8', `Device \`${config.device_id}\` has no 360 S8 Local entities. `
            + `Known devices: ${devices.map((d) => `\`${d}\` (${deviceName(hass, d)})`).join(', ')}.`);
        }
        dev = config.device_id;
      }
      const ents = dev ? all.filter((e) => e.device_id === dev) : all;
      return buildConfig(hass, dev ? deviceName(hass, dev) : '360 S8', ents);
    }
  }

  const TAG = 'll-strategy-dashboard-s8-local';
  if (!customElements.get(TAG)) {
    customElements.define(TAG, S8LocalDashboardStrategy);
    window.customStrategies = window.customStrategies || [];
    window.customStrategies.push({
      type: 's8-local', strategyType: 'dashboard', name: '360 S8 robot vacuum',
      description: 'Status, map, schedules, consumables and history for a 360 S8 (360 S8 Local integration).',
      documentationURL: 'https://github.com/drwahl/360-Smart-Robot-Hassio#dashboard',
    });
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { S8LocalDashboardStrategy, guessKey, loadEntities };
  }
})();
