// Logic test for the card's pending-change flow, run in node with a minimal DOM stub.
const assert = require('assert');
global.HTMLElement = class { querySelector() { return null; } };
global.ResizeObserver = class { observe() {} };
global.localStorage = { _s: {}, getItem(k) { return this._s[k] ?? null; }, setItem(k, v) { this._s[k] = v; } };
global.customElements = { get: () => null, define: (n, c) => { global.Card = c; } };
global.window = {};
global.confirm = () => true; global.prompt = () => '';
require('./s8-map-card.js');

const frame = { width: 400, height: 219, resolution: 0.05, x_min: -11.25, y_min: -1.15 };
const base = [{ id: 0, type: 'wall', points: [[4875, 3181], [5949, 3176]] }];
const added = { id: 1, type: 'no_go', points: [[-4262, 1898], [-3167, 1898], [-3167, 2482], [-4262, 2482]] };

(async () => {
  const c = new Card();
  c.setConfig({});
  c._render = () => {}; c._loadFloor = async () => { c._img = 'x'; };
  let serverZones = base.slice(); let wsCalls = [];
  c._hass = { callWS: async (m) => {
    wsCalls.push(m.type);
    if (m.type === 's8_local/card') return { story_id: 's', frame, rooms: [], zones: serverZones.slice(), snapshots: [] };
    if (m.type === 's8_local/zone') { await new Promise((r) => setTimeout(r, 30)); return { ok: 1 }; }
  } };
  await c._load();
  // Add: pending appears immediately with points, robot acks, map not yet updated
  const p = c._zone('add', { zone_type: 'no_go', points: added.points });
  assert.ok(c._pending && !c._pending.sent, 'pending shown before ack');
  assert.match(c._statusText(), /sending to the robot/);
  await p;
  assert.ok(c._pending && c._pending.sent, 'still pending after ack until map confirms');
  assert.match(c._statusText(), /robot accepted it .* waiting for its map/);
  // Robot map push arrives (with ~1 mm jitter) -> confirmed
  serverZones = base.concat([{ ...added, points: added.points.map(([x, y]) => [x + 1, y - 1]) }]);
  await c._load();
  assert.strictEqual(c._pending, null, 'confirmed when map shows it');
  assert.match(c._msg, /confirmed by the robot/);
  // Delete: pending until the zone disappears
  await c._zone('delete', { zone_id: 1 });
  assert.ok(c._pending && c._pending.action === 'delete');
  serverZones = base.slice(); await c._load();
  assert.strictEqual(c._pending, null);
  // Failure: pending cleared, error shown
  c._hass.callWS = async (m) => { if (m.type === 's8_local/zone') throw new Error('robot is asleep'); return { story_id: 's', frame, rooms: [], zones: base, snapshots: [] }; };
  await c._zone('add', { zone_type: 'wall', points: [[0, 0], [1000, 0]] });
  assert.strictEqual(c._pending, null); assert.match(c._err, /asleep/);
  // Sizing: map fits within max_height keeping aspect; −/＋ persist and clamp.
  global.window.innerHeight = 1000;
  const wrap = { style: {} };
  c.$ = (s) => (s === '.wrap' ? wrap : { clientWidth: 1600 });
  c._config.max_height = '50vh';
  c._fit();
  assert.strictEqual(wrap.style.height, '500px');                       // capped by height
  assert.strictEqual(wrap.style.width, `${Math.round(500 * 400 / 219)}px`); // aspect kept
  c._resize('-'); assert.strictEqual(wrap.style.height, '400px');
  for (let i = 0; i < 10; i++) c._resize('-');
  assert.strictEqual(wrap.style.height, '200px');                       // clamped at 20vh
  c.$ = (s) => (s === '.wrap' ? wrap : { clientWidth: 300 });
  localStorage._s = {}; c._fit();
  assert.strictEqual(wrap.style.width, '300px');                        // narrow screen: width-bound
  // Zone clean: draw -> box stored in mm (normalised, min size), tap removes, start sends rects.
  c.$ = () => null; c._render = () => {};
  c._data = { story_id: 's', frame, rooms: [], zones: base, snapshots: [] };
  await c._action('area');
  assert.strictEqual(c._mode, 'area');
  c._draft = { type: 'area', start: c._px([-3482, 1759]), end: c._px([-5482, -240]) };  // drawn "backwards"
  await c._up();
  assert.deepStrictEqual(c._areas, [[-5482, -240, -3482, 1759]]);
  c._draft = { type: 'area', start: c._px([0, 0]), end: c._px([100, 100]) };          // too small
  await c._up(); assert.strictEqual(c._areas.length, 1); assert.match(c._msg, /too small/);
  let sent = null;
  c._hass.callWS = async (m) => { if (m.type === 's8_local/clean_areas') sent = m; return {}; };
  await c._cleanAreas();
  assert.deepStrictEqual(sent.rects, [[-5482, -240, -3482, 1759]]);
  assert.strictEqual(c._areas.length, 0); assert.strictEqual(c._mode, 'view');
  clearInterval(c._tick); clearInterval(c._timer);
  console.log('card pending-flow tests: OK');
})().catch((e) => { console.error(e); process.exit(1); });
