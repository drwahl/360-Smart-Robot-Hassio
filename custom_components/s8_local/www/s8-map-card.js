/*
 * 360 S8 map card for Home Assistant (s8_local integration).
 *
 *   type: custom:s8-map-card
 *   title: Vacuum            # optional
 *   max_height: 60vh       # optional; map height cap (vh or px). −/＋ on the card adjust it per browser.
 *
 * View: floor plan + rooms, no-go / mop-only zones, virtual walls, dock, robot and its cleaning
 *       path (live while cleaning, refreshed every 3 s; otherwise the last run, faded).
 * Clean: tap rooms to select, then "Clean selected".
 * Edit (admins): draw no-go / mop-only boxes or walls, select a zone to label or delete,
 *                undo the last change. Every edit is snapshotted by the bridge first.
 *
 * Coordinates: the bridge sends map frame + robot millimetre points; this card converts
 * them to the floor image exactly like the bridge renderer (x mirrored, app orientation).
 */
const COLORS = ['#e6194b', '#3cb44b', '#ffe119', '#0082c8', '#f58231', '#911eb4', '#46f0f0',
  '#f032e6', '#d2f53c', '#fabebe', '#008080', '#aa6e28'];
const ZONE_STYLE = {
  no_go: { stroke: '#e00000', fill: 'rgba(224,0,0,0.22)', label: 'No-go' },
  no_mop: { stroke: '#0050f0', fill: 'rgba(0,80,240,0.20)', label: 'No-mop' },
  wall: { stroke: '#e00000', fill: 'none', label: 'Wall' },
  area: { stroke: '#00a050', fill: 'rgba(0,170,80,0.18)', label: 'Clean area' },  // zone clean (not saved)
};
const SCALE = 2; // must match the bridge's /api/card/floor.png scale
const CARD_BUILD = '6';
const LIVE_REFRESH = 3; // seconds between card refreshes while the robot is cleaning

class S8MapCard extends HTMLElement {
  setConfig(config) {
    this._config = { title: 'Map', refresh: 15, ...config };
    this._mode = 'view';       // view | clean | draw_no_go | draw_no_mop | draw_wall
    this._selRooms = new Set();
    this._areas = [];          // zone-clean boxes being drawn: [[x1,y1,x2,y2] mm, ...]
    this._selZone = null;
    this._draft = null;        // {start:[x,y], end:[x,y]} in image px while drawing
    this._pending = null;      // {action, points?, type?, zone_id?, since, sent} until the robot's map confirms
    this._busy = false;
    this._msg = '';
  }

  set hass(hass) {
    const first = !this._built;
    this._hass = hass;
    if (first) { this._built = true; this._build(); this._load(); }
    if (!this._timer && this.isConnected) this._schedule();
  }

  // Poll every LIVE_REFRESH s while the robot cleans (live path/position), else config.refresh.
  _interval() { return (this._data && this._data.cleaning ? LIVE_REFRESH : this._config.refresh) * 1000; }
  _schedule() {
    const ms = this._interval();
    if (this._timer && this._timerMs === ms) return;
    clearInterval(this._timer);
    this._timerMs = ms;
    this._timer = setInterval(() => this._load(), ms);
  }

  disconnectedCallback() {
    clearInterval(this._timer); clearInterval(this._tick); this._timer = null;
    if (this._onWinResize) window.removeEventListener('resize', this._onWinResize);
  }
  connectedCallback() {
    // Re-attaching (e.g. switching dashboard tabs) restarts polling.
    if (this._onWinResize) window.addEventListener('resize', this._onWinResize);
    if (this._hass && !this._timer) { this._load(); this._schedule(); }
  }
  getCardSize() { return 8; }
  static getStubConfig() { return {}; }

  // ---------- data ----------
  async _load() {
    if (this._draft) return;
    try {
      const data = await this._hass.callWS({ type: 's8_local/card' });
      const storyChanged = !this._data || this._data.story_id !== data.story_id;
      this._data = data;
      if (storyChanged || !this._img) await this._loadFloor();
      if (!this._actionErr) this._err = '';
      this._checkPending();
      if (this._timer) this._schedule();  // switch between live and normal refresh
    } catch (e) {
      this._err = `Map unavailable: ${e.message || e}`;
    }
    this._render();
  }

  // A zone change is "pending" from the moment it's sent until the robot's own map push
  // reflects it. While pending, poll fast and draw the expected result dashed.
  _startPending(p) {
    this._pending = { ...p, since: Date.now() };
    clearInterval(this._tick);
    this._tick = setInterval(() => {
      if (!this._pending) return clearInterval(this._tick);
      if (this._pending.sent) this._load(); else this._render();  // tick the timer while sending
    }, 2000);
  }

  _checkPending() {
    const p = this._pending;
    if (!p || !p.sent) return;
    const zones = this._data.zones || [];
    const near = (a, b) => a.length === b.length && a.every((q, i) => Math.abs(q[0] - b[i][0]) <= 20 && Math.abs(q[1] - b[i][1]) <= 20);
    let done = false;
    if (p.action === 'add') done = zones.some((z) => near(z.points, p.points));
    else if (p.action === 'delete') done = !zones.some((z) => p.points && near(z.points, p.points));
    else done = true;  // restore/label: the bridge view is authoritative
    const secs = Math.round((Date.now() - p.since) / 1000);
    if (done) {
      this._msg = `${p.what} confirmed by the robot (${secs} s).`;
      this._pending = null;
    } else if (secs > 120) {
      this._err = `${p.what}: the robot accepted it but its map hasn't shown it after ${secs} s. Refresh later.`;
      this._pending = null;
    }
  }

  async _loadFloor() {
    const resp = await fetch('/api/s8_local/floor.png?ts=' + Date.now(),
      { headers: { Authorization: `Bearer ${this._hass.auth.data.access_token}` } });
    if (!resp.ok) throw new Error(`floor image HTTP ${resp.status}`);
    const blob = await resp.blob();
    if (this._imgUrl) URL.revokeObjectURL(this._imgUrl);
    this._imgUrl = URL.createObjectURL(blob);
    this._img = this._imgUrl;
  }

  // mm -> image px (same transform as the bridge renderer)
  _px([x, y]) {
    const f = this._data.frame;
    return [(f.width - (x / 1000 - f.x_min) / f.resolution) * SCALE, ((y / 1000 - f.y_min) / f.resolution) * SCALE];
  }

  // image px -> mm
  _mm([px, py]) {
    const f = this._data.frame;
    return [Math.round(((f.width - px / SCALE) * f.resolution + f.x_min) * 1000),
      Math.round(((py / SCALE) * f.resolution + f.y_min) * 1000)];
  }

  _isAdmin() { return !!(this._hass.user && this._hass.user.is_admin); }

  // ---------- DOM ----------
  _build() {
    // Layout: header row (title + size buttons), toolbar, status, selection, then the map.
    // Nothing important sits below the map. The map is fitted to a max height (config
    // `max_height`, default 60vh) keeping its aspect ratio; −/＋ adjust it and are remembered.
    this.innerHTML = `
      <ha-card>
        <style>
          .s8 { padding: 8px 12px 12px; }
          .s8 .top { display: flex; align-items: center; gap: 8px; }
          .s8 .title { font-size: 1.25em; font-weight: 500; flex: 1; }
          .s8 .bar { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0; align-items: center; }
          .s8 button { border: 1px solid var(--divider-color); background: var(--card-background-color);
            color: var(--primary-text-color); border-radius: 6px; padding: 4px 10px; cursor: pointer; font: inherit; }
          .s8 button.on { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
          .s8 button:disabled { opacity: .45; cursor: default; }
          .s8 .size button { padding: 2px 9px; }
          .s8 .stage { display: flex; justify-content: center; }
          .s8 .wrap { position: relative; overflow: hidden; border-radius: 6px; background: #ddd; touch-action: none;
            max-width: 100%; }
          .s8 svg { position: absolute; inset: 0; width: 100%; height: 100%; }
          .s8 img { display: block; width: 100%; height: 100%; image-rendering: pixelated; user-select: none; -webkit-user-drag: none; }
          .s8 .msg { min-height: 1.3em; font-size: .9em; color: var(--secondary-text-color); margin-bottom: 4px; }
          .s8 .err { color: var(--error-color, #c00); }
          .s8 .sel { display: flex; gap: 6px; align-items: center; margin-bottom: 6px; flex-wrap: wrap;
            padding: 6px 8px; border-radius: 6px; background: var(--secondary-background-color); }
          .s8 .sel:empty { display: none; }
          .s8 input { font: inherit; padding: 3px 6px; border-radius: 4px; border: 1px solid var(--divider-color);
            background: var(--card-background-color); color: var(--primary-text-color); }
          .s8 .legend { font-size: .8em; color: var(--warning-color, #b36b00); margin-bottom: 4px; }
          .s8 .legend:empty { display: none; }
        </style>
        <div class="s8">
          <div class="top"><div class="title"></div>
            <span class="size"><button data-s="-" title="Smaller map">−</button> <button data-s="+" title="Bigger map">＋</button></span></div>
          <div class="bar"></div>
          <div class="msg"></div>
          <div class="legend"></div>
          <div class="sel"></div>
          <div class="stage"><div class="wrap"><img alt=""><svg></svg></div></div>
        </div>
      </ha-card>`;
    this.$ = (s) => this.querySelector(s);
    const svg = this.$('svg');
    svg.addEventListener('pointerdown', (e) => this._down(e));
    svg.addEventListener('pointermove', (e) => this._move(e));
    svg.addEventListener('pointerup', (e) => this._up(e));
    svg.addEventListener('pointercancel', () => { this._draft = null; this._render(); });
    this.querySelectorAll('.size button').forEach((b) => b.addEventListener('click', () => this._resize(b.dataset.s)));
    this._ro = new ResizeObserver(() => this._fit());
    this._ro.observe(this.$('.stage'));
    window.addEventListener('resize', this._onWinResize = () => this._fit());
  }

  // ---------- sizing ----------
  _sizeKey() { return 's8-map-card-height:' + (this._config.title || ''); }

  _maxHeightPx() {
    const saved = parseFloat(localStorage.getItem(this._sizeKey()));
    if (saved > 0) return saved * window.innerHeight / 100;
    const cfg = String(this._config.max_height || '60vh').trim();
    const n = parseFloat(cfg);
    if (cfg.endsWith('vh')) return n * window.innerHeight / 100;
    return n > 0 ? n : window.innerHeight * 0.6;  // px
  }

  _resize(dir) {
    const cur = (this._maxHeightPx() / window.innerHeight) * 100;
    const next = Math.max(20, Math.min(95, cur + (dir === '+' ? 10 : -10)));
    localStorage.setItem(this._sizeKey(), String(next));
    this._fit();
  }

  _fit() {
    if (!this._data || !this.$) return;
    const f = this._data.frame;
    const aspect = f.width / f.height;
    const avail = this.$('.stage').clientWidth || this.clientWidth;
    let w = avail, h = w / aspect;
    const maxH = this._maxHeightPx();
    if (h > maxH) { h = maxH; w = h * aspect; }
    const wrap = this.$('.wrap');
    wrap.style.width = `${Math.round(w)}px`;
    wrap.style.height = `${Math.round(h)}px`;
  }

  _render() {
    if (!this.$) return;
    this.$('.title').textContent = this._config.title;
    const msgEl = this.$('.msg');
    msgEl.textContent = this._err || this._statusText() || this._msg;
    msgEl.className = 'msg' + (this._err ? ' err' : '');
    if (!this._data || !this._img) { this.$('.bar').innerHTML = ''; return; }
    this._renderBar();
    const img = this.$('img');
    if (img.getAttribute('src') !== this._img) img.src = this._img;
    const f = this._data.frame;
    const W = f.width * SCALE, H = f.height * SCALE;
    const svg = this.$('svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.innerHTML = this._svgBody();
    if (!this.$('.wrap').style.height) this._fit();
    this._renderSelection();
    this.$('.legend').textContent = this._data.asleep
      ? 'Robot is asleep: edits will fail unless auto-wake is on (or press a button on the robot).' : '';
  }

  _renderBar() {
    const admin = this._isAdmin();
    const m = this._mode;
    const b = (id, text, on, dis) => `<button data-a="${id}" class="${on ? 'on' : ''}" ${dis ? 'disabled' : ''}>${text}</button>`;
    const snaps = this._data.snapshots || [];
    this.$('.bar').innerHTML =
      b('view', 'View', m === 'view') +
      b('clean', 'Clean rooms', m === 'clean') +
      b('area', 'Clean area', m === 'area') +
      (admin ? b('draw_no_go', '＋ No-go', m === 'draw_no_go', this._pending) + b('draw_no_mop', '＋ No-mop', m === 'draw_no_mop', this._pending) +
        b('draw_wall', '＋ Wall', m === 'draw_wall', this._pending) + b('undo', '↶ Undo', false, !snaps.length || this._busy || this._pending) : '') +
      (m === 'clean' ? b('go', `Clean selected (${this._selRooms.size})`, false, !this._selRooms.size || this._busy) : '') +
      (m === 'area' ? b('go_area', `Start (${this._areas.length})`, false, !this._areas.length || this._busy) +
        b('clear_area', 'Clear', false, !this._areas.length || this._busy) : '');
    this.$('.bar').querySelectorAll('button').forEach((el) => el.addEventListener('click', () => this._action(el.dataset.a)));
  }

  _svgBody() {
    const d = this._data;
    const pts = (arr) => arr.map((p) => this._px(p).join(',')).join(' ');
    let out = '';
    // rooms
    for (const r of d.rooms) {
      if (!r.points || r.points.length < 3) continue;
      const c = COLORS[r.id % COLORS.length];
      const sel = this._selRooms.has(r.id);
      const [cx, cy] = this._centroid(r.points.map((p) => this._px(p)));
      out += `<polygon data-room="${r.id}" points="${pts(r.points)}" fill="${c}" fill-opacity="${sel ? 0.55 : 0.22}"
                stroke="${c}" stroke-width="${sel ? 4 : 1.5}" style="cursor:${this._mode === 'clean' ? 'pointer' : 'default'}"/>`;
      out += `<text x="${cx}" y="${cy}" font-size="18" text-anchor="middle" fill="#111" stroke="#fff" stroke-width="3"
                paint-order="stroke" pointer-events="none">${this._esc(r.name)}</text>`;
    }
    // cleaning path: under the zones, thin and semi-transparent
    out += this._pathSvg();
    // zones
    for (const z of d.zones) {
      const st = ZONE_STYLE[z.type] || ZONE_STYLE.no_go;
      const sel = this._selZone === z.id;
      const p = z.points.map((q) => this._px(q));
      if (z.type === 'wall' || p.length === 2) {
        out += `<line data-zone="${z.id}" x1="${p[0][0]}" y1="${p[0][1]}" x2="${p[1][0]}" y2="${p[1][1]}"
                  stroke="${st.stroke}" stroke-width="${sel ? 9 : 6}" stroke-linecap="round" style="cursor:pointer"/>`;
        out += `<line data-zone="${z.id}" x1="${p[0][0]}" y1="${p[0][1]}" x2="${p[1][0]}" y2="${p[1][1]}"
                  stroke="transparent" stroke-width="24" style="cursor:pointer"/>`;
      } else {
        out += `<polygon data-zone="${z.id}" points="${p.map((q) => q.join(',')).join(' ')}" fill="${st.fill}"
                  stroke="${st.stroke}" stroke-width="${sel ? 5 : 2.5}" stroke-dasharray="${z.type === 'no_mop' ? '10 6' : ''}"
                  style="cursor:pointer"/>`;
      }
      if (z.label) {
        const [cx, cy] = this._centroid(p);
        out += `<text x="${cx}" y="${cy - 8}" font-size="15" text-anchor="middle" fill="${st.stroke}" stroke="#fff"
                  stroke-width="3" paint-order="stroke" pointer-events="none">${this._esc(z.label)}</text>`;
      }
    }
    // dock: [x, y] mm (learned from where the robot sits while charging)
    if (d.dock) {
      const [x, y] = this._px(d.dock);
      out += `<g pointer-events="none"><circle cx="${x}" cy="${y}" r="11" fill="#00b400" stroke="#fff" stroke-width="3"/>
                <path d="M${x - 5} ${y + 1} L${x} ${y - 5} L${x + 5} ${y + 1} M${x - 3.5} ${y} V${y + 5} H${x + 3.5} V${y}"
                  fill="none" stroke="#fff" stroke-width="2" stroke-linejoin="round"/><title>Dock</title></g>`;
    }
    out += this._robotSvg();
    // zone-clean boxes (numbered, tap to remove)
    this._areas.forEach((r, i) => {
      const [a, b] = [this._px([r[0], r[1]]), this._px([r[2], r[3]])];
      const x = Math.min(a[0], b[0]), y = Math.min(a[1], b[1]), w = Math.abs(b[0] - a[0]), h = Math.abs(b[1] - a[1]);
      out += `<rect data-area="${i}" x="${x}" y="${y}" width="${w}" height="${h}" fill="rgba(0,170,80,.22)"
                stroke="#00a050" stroke-width="3" style="cursor:pointer"/>`;
      out += `<text x="${x + w / 2}" y="${y + h / 2 + 7}" font-size="22" font-weight="bold" text-anchor="middle"
                fill="#00703a" stroke="#fff" stroke-width="3" paint-order="stroke" pointer-events="none">${i + 1}</text>`;
    });
    // draft shape
    if (this._draft) {
      const [a, b] = [this._draft.start, this._draft.end];
      const st = ZONE_STYLE[this._draft.type];
      if (this._draft.type === 'wall') {
        out += `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="${st.stroke}" stroke-width="6" stroke-dasharray="8 6"/>`;
      } else {
        const x = Math.min(a[0], b[0]), y = Math.min(a[1], b[1]);
        out += `<rect x="${x}" y="${y}" width="${Math.abs(b[0] - a[0])}" height="${Math.abs(b[1] - a[1])}"
                  fill="${st.fill}" stroke="${st.stroke}" stroke-width="3" stroke-dasharray="8 6"/>`;
      }
    }
    // pending change: expected result, dashed + pulsing, until the robot's map confirms it
    const pd = this._pending;
    if (pd && pd.points && (pd.action === 'add' || pd.action === 'delete')) {
      const st = ZONE_STYLE[pd.type] || ZONE_STYLE.no_go;
      const p = pd.points.map((q) => this._px(q));
      const color = pd.action === 'delete' ? '#888' : st.stroke;
      const anim = '<animate attributeName="stroke-opacity" values="1;0.25;1" dur="1.4s" repeatCount="indefinite"/>';
      if (p.length === 2) {
        out += `<line x1="${p[0][0]}" y1="${p[0][1]}" x2="${p[1][0]}" y2="${p[1][1]}" stroke="${color}"
                  stroke-width="7" stroke-dasharray="10 7" pointer-events="none">${anim}</line>`;
      } else {
        out += `<polygon points="${p.map((q) => q.join(',')).join(' ')}" fill="${pd.action === 'delete' ? 'rgba(128,128,128,.25)' : st.fill}"
                  stroke="${color}" stroke-width="3.5" stroke-dasharray="10 7" pointer-events="none">${anim}</polygon>`;
      }
    }
    return out;
  }

  // Cleaning path as one polyline (mm points -> image px). Live run: blue; last run: faded grey.
  _pathSvg() {
    const p = this._data.path;
    if (!p || !Array.isArray(p.points) || p.points.length < 2) return '';
    const pts = p.points.map((q) => this._px(q).map((v) => Math.round(v * 10) / 10).join(',')).join(' ');
    const live = !!p.active;
    return `<polyline class="path" points="${pts}" fill="none" stroke="${live ? '#1e64ff' : '#666'}"
              stroke-opacity="${live ? 0.55 : 0.3}" stroke-width="${live ? 2.5 : 2}" stroke-linejoin="round"
              stroke-linecap="round" pointer-events="none"/>`;
  }

  // Robot marker at its reported position. No heading arrow: the unit of `phi` is unconfirmed.
  // Hidden while docked (the dock icon is there) and when the position is unknown ([0, 0]).
  _robotSvg() {
    const r = this._data.robot;
    const pos = r && r.pos;
    if (!Array.isArray(pos) || pos.length !== 2 || (pos[0] === 0 && pos[1] === 0)) return '';
    if (['charge', 'fullcharge'].includes(r.mode) && this._data.dock) return '';
    const [x, y] = this._px(pos);
    const live = !!this._data.cleaning;
    return `<g class="robot" pointer-events="none"><circle cx="${x}" cy="${y}" r="10" fill="${live ? '#1e64ff' : '#555'}"
              stroke="#fff" stroke-width="3"/><circle cx="${x}" cy="${y}" r="3.5" fill="#fff"/>
              <title>Robot (${this._esc(r.mode || '?')})</title></g>`;
  }

  _renderSelection() {
    const el = this.$('.sel');
    const z = this._data.zones.find((q) => q.id === this._selZone);
    if (!z || !this._isAdmin()) { el.innerHTML = ''; return; }
    el.innerHTML = `<b>${ZONE_STYLE[z.type].label} #${z.id}</b>
      <input class="lbl" placeholder="Label" maxlength="48" value="${this._esc(z.label || '')}">
      <button data-z="label">Save label</button>
      <button data-z="delete">Delete</button>
      <button data-z="close">✕</button>`;
    el.querySelector('[data-z=label]').addEventListener('click', () => this._zone('label', { zone_id: z.id, label: el.querySelector('.lbl').value }));
    el.querySelector('[data-z=delete]').addEventListener('click', () => {
      if (confirm(`Delete ${ZONE_STYLE[z.type].label.toLowerCase()} ${z.label ? '"' + z.label + '"' : '#' + z.id}?`))
        this._zone('delete', { zone_id: z.id });
    });
    el.querySelector('[data-z=close]').addEventListener('click', () => { this._selZone = null; this._render(); });
  }

  // ---------- interaction ----------
  _imgPoint(e) {
    const svg = this.$('svg');
    const r = svg.getBoundingClientRect();
    const f = this._data.frame;
    return [(e.clientX - r.left) / r.width * f.width * SCALE, (e.clientY - r.top) / r.height * f.height * SCALE];
  }

  _down(e) {
    if (!this._data || this._busy) return;
    const t = e.target;
    if (this._mode === 'area' && t.dataset.area !== undefined) {   // tap a box to remove it
      this._areas.splice(+t.dataset.area, 1); this._render(); return;
    }
    if (this._mode.startsWith('draw_') || this._mode === 'area') {
      if (this._mode === 'area' && this._areas.length >= 5) { this._msg = 'At most 5 areas.'; this._render(); return; }
      const p = this._imgPoint(e);
      this._draft = { type: this._mode === 'area' ? 'area' : this._mode.slice(5), start: p, end: p };
      this.$('svg').setPointerCapture(e.pointerId);
      this._render();
      return;
    }
    if (this._mode === 'clean' && t.dataset.room !== undefined) {
      const id = +t.dataset.room;
      this._selRooms.has(id) ? this._selRooms.delete(id) : this._selRooms.add(id);
      this._render();
      return;
    }
    if (t.dataset.zone !== undefined) { this._selZone = +t.dataset.zone; this._render(); return; }
    if (this._selZone !== null) { this._selZone = null; this._render(); }
  }

  _move(e) {
    if (!this._draft) return;
    this._draft.end = this._imgPoint(e);
    this._render();
  }

  async _up() {
    const d = this._draft;
    if (!d) return;
    this._draft = null;
    const [a, b] = [d.start, d.end];
    const tooSmall = Math.hypot(b[0] - a[0], b[1] - a[1]) < 8;
    if (tooSmall) { this._msg = 'Drag to draw (shape too small).'; this._render(); return; }
    if (d.type === 'area') {
      const [x1, y1] = this._mm(a), [x2, y2] = this._mm(b);
      if (Math.abs(x2 - x1) < 300 || Math.abs(y2 - y1) < 300) {
        this._msg = 'Area too small (min 0.3 m each side).'; this._render(); return;
      }
      this._areas.push([Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)]);
      this._msg = `${this._areas.length} area(s). Draw more, tap one to remove, or press Start.`;
      this._render(); return;
    }
    let points;
    if (d.type === 'wall') points = [this._mm(a), this._mm(b)];
    else {
      const [x1, y1] = this._mm(a), [x2, y2] = this._mm(b);
      const lx = Math.min(x1, x2), hx = Math.max(x1, x2), ly = Math.min(y1, y2), hy = Math.max(y1, y2);
      points = [[lx, ly], [hx, ly], [hx, hy], [lx, hy]];
    }
    const label = prompt(`Label for this ${ZONE_STYLE[d.type].label.toLowerCase()} (optional):`, '');
    if (label === null) { this._render(); return; } // cancelled
    this._mode = 'view';
    await this._zone('add', { zone_type: d.type, points, label: label || undefined });
  }

  async _action(a) {
    if (a === 'go') return this._cleanRooms();
    if (a === 'go_area') return this._cleanAreas();
    if (a === 'clear_area') { this._areas = []; this._msg = 'Draw a box around the area to clean.'; this._render(); return; }
    if (a === 'undo') {
      const s = (this._data.snapshots || [])[0];
      if (s && confirm('Undo the last zone change?')) await this._zone('restore', { snapshot: s.id });
      return;
    }
    this._mode = a;
    this._selZone = null;
    if (a !== 'clean') this._selRooms.clear();
    if (a !== 'area') this._areas = [];
    this._msg = a.startsWith('draw_') ? 'Drag on the map to draw. You can label it afterwards.' :
      a === 'clean' ? 'Tap rooms to select them.' :
      a === 'area' ? 'Draw a box around the area to clean (up to 5), then press Start.' : '';
    this._render();
  }

  async _cleanAreas() {
    const n = this._areas.length;
    if (!n || !confirm(`Start cleaning ${n} area${n > 1 ? 's' : ''}? The robot will leave the dock.`)) return;
    this._busy = true; this._err = ''; this._actionErr = false;
    const t0 = Date.now();
    const tick = setInterval(() => { this._msg = `Starting zone clean… ${Math.round((Date.now() - t0) / 1000)} s`; this._render(); }, 1000);
    try {
      await this._hass.callWS({ type: 's8_local/clean_areas', rects: this._areas });
      this._msg = `Zone clean started (${n} area${n > 1 ? 's' : ''}). Use the vacuum card to pause or send it home.`;
      this._areas = []; this._mode = 'view';
    } catch (e) { this._err = `Failed: ${e.message || e}`; this._actionErr = true; }
    clearInterval(tick);
    this._busy = false; this._render();
    if (this._actionErr) setTimeout(() => { this._err = ''; this._actionErr = false; this._render(); }, 10000);
  }

  async _zone(action, payload) {
    // Pending overlay: show the expected result immediately, with an elapsed-time counter.
    const z = (this._data.zones || []).find((q) => q.id === payload.zone_id);
    const what = { add: `New ${ZONE_STYLE[payload.zone_type]?.label.toLowerCase() || 'zone'}`, delete: 'Delete',
                   restore: 'Undo', label: 'Label' }[action];
    if (action !== 'label') {
      this._startPending({ action, what, sent: false,
        points: action === 'add' ? payload.points : z?.points, type: action === 'add' ? payload.zone_type : z?.type });
    }
    this._busy = true; this._selZone = null; this._err = ''; this._actionErr = false; this._render();
    try {
      await this._hass.callWS({ type: 's8_local/zone', action, ...payload });
      if (this._pending) { this._pending.sent = true; this._pending.ackSecs = Math.round((Date.now() - this._pending.since) / 1000); }
      this._msg = action === 'label' ? 'Label saved.' : '';
    } catch (e) {
      this._pending = null;
      this._msg = ''; this._err = `Failed: ${e.message || e}`; this._actionErr = true;
    }
    this._busy = false;
    await this._load();
    if (this._actionErr) setTimeout(() => { this._err = ''; this._actionErr = false; this._render(); }, 10000);
  }

  _statusText() {
    const p = this._pending;
    if (!p) return '';
    const secs = Math.round((Date.now() - p.since) / 1000);
    return p.sent ? `${p.what}: robot accepted it (${p.ackSecs} s); waiting for its map to show it… ${secs} s`
                  : `${p.what}: sending to the robot… ${secs} s`;
  }

  async _cleanRooms() {
    const ids = [...this._selRooms];
    const names = this._data.rooms.filter((r) => this._selRooms.has(r.id)).map((r) => r.name).join(', ');
    if (!confirm(`Start cleaning: ${names}?`)) return;
    this._busy = true; this._render();
    try {
      await this._hass.callWS({ type: 's8_local/clean_rooms', rooms: ids });
      this._msg = `Cleaning ${names}.`; this._selRooms.clear(); this._mode = 'view';
    } catch (e) { this._err = `Failed: ${e.message || e}`; }
    this._busy = false; this._render();
  }

  // ---------- utils ----------
  _centroid(p) { const n = p.length; return [p.reduce((s, q) => s + q[0], 0) / n, p.reduce((s, q) => s + q[1], 0) / n]; }
  _esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
}

if (!customElements.get('s8-map-card')) {
  customElements.define('s8-map-card', S8MapCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: 's8-map-card', name: '360 S8 map', description: 'Interactive map: rooms, zones, walls', preview: false });
}
