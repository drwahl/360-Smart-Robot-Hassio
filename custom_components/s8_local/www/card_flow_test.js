// Logic test for the card's pending-change flow, run in node with a minimal DOM stub.
const assert = require('assert');
global.HTMLElement = class { querySelector() { return null; } };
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
  clearInterval(c._tick); clearInterval(c._timer);
  console.log('card pending-flow tests: OK');
})().catch((e) => { console.error(e); process.exit(1); });
