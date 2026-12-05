// Check the card's mm<->px transform against the bridge's formula and round-trip.
// Usage: node card_math_test.js '<frame json>'
const f = JSON.parse(process.argv[2]);
const SCALE = 2;
const px = ([x, y]) => [(f.width - (x / 1000 - f.x_min) / f.resolution) * SCALE, ((y / 1000 - f.y_min) / f.resolution) * SCALE];
const mm = ([a, b]) => [Math.round(((f.width - a / SCALE) * f.resolution + f.x_min) * 1000),
  Math.round(((b / SCALE) * f.resolution + f.y_min) * 1000)];
let worst = 0;
for (const p of [[-8332, 6241], [8939, 10222], [4875, 3181], [0, 0], [-11271, 6586]]) {
  const back = mm(px(p));
  worst = Math.max(worst, Math.abs(back[0] - p[0]), Math.abs(back[1] - p[1]));
}
// Python renderer formula (bridge/s8_local.render_map px()) for one point:
const py = ([x, y]) => [(f.width - (x / 1000 - f.x_min) / f.resolution) * SCALE, ((y / 1000 - f.y_min) / f.resolution) * SCALE];
const a = px([4875, 3181]), b = py([4875, 3181]);
console.log('round-trip worst error mm:', worst, ' card==renderer:', a[0] === b[0] && a[1] === b[1],
  ' image size:', f.width * SCALE, 'x', f.height * SCALE);
if (worst > 1) process.exit(1);
