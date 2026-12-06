// Rendering test for the live path / robot marker and the live refresh rate (node, no DOM).
const assert = require('assert');
global.HTMLElement = class { querySelector() { return null; } };
global.ResizeObserver = class { observe() {} };
global.localStorage = { _s: {}, getItem(k) { return this._s[k] ?? null; }, setItem(k, v) { this._s[k] = v; } };
global.customElements = { get: () => null, define: (n, c) => { global.Card = c; } };
global.window = {};
require('./s8-map-card.js');

const frame = { width: 400, height: 219, resolution: 0.05, x_min: -11.25, y_min: -1.15 };
const zone = { id: 0, type: 'no_go', points: [[0, 0], [500, 0], [500, 500], [0, 500]] };
const path = [[-235, 51], [-228, 158], [-100, 300]];

(async () => {
  const c = new Card();
  c.setConfig({});
  c._render = () => {}; c._loadFloor = async () => { c._img = 'x'; };
  let server = { story_id: 's', frame, rooms: [], zones: [zone], snapshots: [], dock: [0, 0],
    robot: { pos: [-100, 300], phi: 0, mode: 'sweep' }, cleaning: true,
    path: { path_id: 66419, active: true, total: 3, points: path } };
  c._hass = { callWS: async () => JSON.parse(JSON.stringify(server)) };
  await c._load();

  // Path polyline: drawn before (under) the zones, points converted with _px, live style.
  let svg = c._svgBody();
  const iPath = svg.indexOf('class="path"'), iZone = svg.indexOf('data-zone=');
  assert.ok(iPath >= 0 && iZone > iPath, 'path drawn under zones');
  const m = svg.match(/class="path" points="([^"]+)"/);
  const drawn = m[1].split(' ').map((s) => s.split(',').map(Number));
  assert.strictEqual(drawn.length, 3);
  drawn.forEach((p, i) => { const e = c._px(path[i]); assert.ok(Math.abs(p[0] - e[0]) < 0.06 && Math.abs(p[1] - e[1]) < 0.06); });
  assert.match(svg, /class="path"[^>]*stroke-opacity="0.55"/);
  assert.match(svg, /pointer-events="none"/);
  // Robot marker at its pos; above the zones.
  const [rx, ry] = c._px([-100, 300]);
  const iRobot = svg.indexOf('class="robot"');
  assert.ok(iRobot > iZone, 'robot drawn over zones');
  assert.ok(svg.includes(`cx="${rx}" cy="${ry}"`), 'robot at pos');

  // Live refresh: cleaning -> 3 s timer; stopped -> back to config refresh (15 s).
  c._schedule();
  assert.strictEqual(c._timerMs, 3000);
  server = { ...server, cleaning: false, robot: { pos: [0, 0], mode: 'idle' },
    path: { path_id: 66419, active: false, total: 3, points: path } };
  await c._load();
  assert.strictEqual(c._timerMs, 15000);
  svg = c._svgBody();
  assert.match(svg, /class="path"[^>]*stroke-opacity="0.3"/);   // last run: faded
  assert.ok(!svg.includes('class="robot"'), 'no marker at unknown pos [0,0]');

  // Docked: dock icon shown, robot marker hidden. No path / short path: nothing drawn.
  c._data = { ...c._data, robot: { pos: [10, 10], mode: 'charge' }, path: null };
  svg = c._svgBody();
  assert.ok(!svg.includes('class="robot"') && !svg.includes('class="path"'));
  c._data = { ...c._data, robot: { pos: [10, 10], mode: 'pause' }, path: { points: [[1, 1]] } };
  svg = c._svgBody();
  assert.ok(svg.includes('class="robot"') && !svg.includes('class="path"'));
  // Old bridge without path/robot fields still renders.
  c._data = { story_id: 's', frame, rooms: [], zones: [], snapshots: [] };
  assert.strictEqual(typeof c._svgBody(), 'string');
  clearInterval(c._timer); clearInterval(c._tick);
  console.log('card path tests: OK');
})().catch((e) => { console.error(e); process.exit(1); });
