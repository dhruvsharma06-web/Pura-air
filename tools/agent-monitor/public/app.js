import { robotMarkup } from '/robots.js';

const NS = 'http://www.w3.org/2000/svg';
const $ = (s) => document.querySelector(s);
const svg = $('#svg'), stage = $('#stage');
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');

let snap = null, offset = 0, selected = null, connected = false;
const nodes = new Map();

// ---------- helpers ----------
function el(tag, attrs = {}, kids = []) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'text') e.textContent = v; else if (k === 'class') e.className = v; else e.setAttribute(k, v);
  }
  for (const c of [].concat(kids)) if (c != null) e.append(c);
  return e;
}
function sv(tag, attrs = {}) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}
const nowMs = () => Date.now() + offset;
function fmtDur(ms) {
  if (!(ms >= 0)) return '-';
  const s = Math.floor(ms / 1000);
  if (s < 60) return s + 's';
  const m = Math.floor(s / 60);
  if (m < 60) return m + 'm ' + String(s % 60).padStart(2, '0') + 's';
  return Math.floor(m / 60) + 'h ' + String(m % 60).padStart(2, '0') + 'm';
}
function fmtTok(n) {
  if (n >= 1e6) return (n / 1e6).toFixed(n >= 1e7 ? 1 : 2) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(n >= 1e5 ? 0 : 1) + 'k';
  return String(n);
}
function fmtCost(c) {
  if (c == null) return 'unknown';
  if (c > 0 && c < 0.01) return '<$0.01';
  return '$' + c.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function costStr(c, st) { return st === 'unknown' ? 'unknown' : fmtCost(c) + (st === 'partial' ? ' + unknown' : ''); }
const clock = (t) => new Date(t).toLocaleTimeString([], { hour12: false });
const WORD = { working: 'Working', waiting: 'Waiting', 'waiting-you': 'Waiting for you', done: 'Done', stale: 'Idle', error: 'Error' };
const dispStatus = (a) => (a.error && a.status !== 'done' ? 'error' : a.status);
const dotClass = (s) => ({ working: 'd-working', waiting: 'd-waiting', 'waiting-you': 'd-waiting', error: 'd-error' }[s] || 'd-done');
function timeSpan(a) {
  const s = el('span', { class: 't', 'data-s': a.startTs, 'data-e': a.endTs || '' });
  s.textContent = fmtDur((a.endTs || nowMs()) - a.startTs);
  return s;
}

// ---------- layout ----------
const TIER = { large: 1, medium: 0.84, small: 0.66 };
function layout(agents, W, H) {
  const lead = agents.find((a) => a.isMain);
  const subs = agents.filter((a) => !a.isMain);
  const rank = { working: 0, 'waiting-you': 1, waiting: 1 };
  const prom = subs.filter((a) => (a.status in rank) || (a.error && a.status !== 'done'));
  prom.sort((a, b) => (rank[a.status] ?? 2) - (rank[b.status] ?? 2) || a.startTs - b.startTs);
  const ringAgents = prom.slice(0, 12).sort((a, b) => a.startTs - b.startTs || (a.id < b.id ? -1 : 1));
  const ringIds = new Set(ringAgents.map((a) => a.id));
  const dockAgents = subs.filter((a) => !ringIds.has(a.id)).sort((a, b) => b.lastTs - a.lastTs);

  const per = Math.max(1, Math.floor((W - 40) / 96));
  const rows = dockAgents.length ? Math.min(2, Math.ceil(dockAgents.length / per)) : 0;
  const dockH = rows ? rows * 84 + 14 : 0;
  const cap = rows * per;
  const shown = dockAgents.length > cap ? dockAgents.slice(0, cap - 1) : dockAgents;
  const more = dockAgents.length - shown.length;

  const Hs = H - dockH;
  const n = ringAgents.length;
  const two = false;
  const nOut = n;
  const crowd = n > 6;
  const perim = 2 * Math.PI * Math.sqrt(((W / 2) ** 2 + (Hs * 0.35) ** 2) / 2);
  const f = Math.max(0.5, Math.min(1, perim / (Math.max(nOut, 1) * (crowd ? 150 : 190))));
  const ry = Math.max(110, (Hs - 86 - 138 * f) / 2);
  const cy = 8 + 80 * f + ry;
  const rx = Math.max(150, W / 2 - 100);
  const cx = W / 2;
  const ls = Math.max(0.7, Math.min(1.3, Hs / 560, W / 640)) * (crowd ? 0.85 : 1);
  const placed = [];
  const place = (list, rxx, ryy, sc, half) => {
    const k = list.length;
    list.forEach((a, i) => {
      const ang = (-90 + (360 * (i + (half ? 0.5 : 0))) / k) * (Math.PI / 180);
      placed.push({ a, x: cx + rxx * Math.cos(ang), y: cy + ryy * Math.sin(ang), s: TIER[a.tier] * sc, compact: crowd });
    });
  };
  const outer = ringAgents.slice(0, nOut), inner = ringAgents.slice(nOut);
  place(outer, rx, ry, f, outer.length % 2 === 0);
  place(inner, rx * 0.58, ry * 0.58, f * 0.92, true);
  return { lead, cx, cy, ls, rx, ry, two, placed, dock: shown, more, per, dockTop: Hs + 6, W, H };
}

// ---------- stage rendering ----------
const gRings = sv('g'), gLines = sv('g'), gPulse = sv('g'), gNodes = sv('g'), gDock = sv('g');
svg.append(gRings, gLines, gPulse, gDock, gNodes);

function statusClass(a) { return 's-' + dispStatus(a); }

function makeNode(a, kind) {
  const g = sv('g', { class: 'node', tabindex: '0', role: 'button' });
  const rs = sv('g', { class: 'rs' });
  const ring = sv('circle', { class: 'sel-ring', cx: 0, cy: -10, r: 62 });
  const fo = sv('foreignObject');
  const lbl = document.createElement('div');
  fo.append(lbl);
  g.append(ring, rs, fo);
  g.addEventListener('click', () => select(a.id));
  g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(a.id); } });
  const n = { g, rs, ring, fo, lbl, kind, role: null, id: a.id };
  return n;
}

function applyNode(n, a, p, kind) {
  if (n.role !== a.role) { n.rs.innerHTML = robotMarkup(a.role); n.role = a.role; }
  const robot = n.rs.firstElementChild;
  const cls = 'robot role-' + a.role + ' ' + statusClass(a);
  if (robot.getAttribute('class') !== cls) robot.setAttribute('class', cls);
  const s = p.s;
  n.g.setAttribute('transform', `translate(${p.x.toFixed(1)} ${p.y.toFixed(1)})`);
  n.rs.setAttribute('transform', `scale(${s.toFixed(3)})`);
  n.ring.setAttribute('r', (68 * s).toFixed(1)); n.ring.setAttribute('cy', (-10 * s).toFixed(1));
  const st = dispStatus(a);
  n.g.classList.toggle('selected', selected === a.id);
  n.g.classList.toggle('fade', kind === 'dock');
  n.g.setAttribute('aria-pressed', String(selected === a.id));
  n.g.setAttribute('aria-label', `${a.name}, ${a.modelLabel}, ${WORD[st]}, ${a.task}`);
  if (kind === 'dock') {
    n.fo.setAttribute('x', -46); n.fo.setAttribute('y', 58 * s + 4); n.fo.setAttribute('width', 92); n.fo.setAttribute('height', 20);
    n.lbl.className = 'dock-lbl';
    n.lbl.textContent = a.name; n.lbl.title = `${a.name} - ${a.modelLabel} - ${WORD[st]}`;
    return;
  }
  const w = p.compact ? 120 : (a.isMain ? 190 : 170);
  const h = a.isMain ? 66 : (p.compact ? 50 : 66);
  n.fo.setAttribute('x', -w / 2); n.fo.setAttribute('y', 58 * s + 6); n.fo.setAttribute('width', w); n.fo.setAttribute('height', h);
  n.lbl.className = 'lbl st-' + st + (a.isMain ? ' lead' : '');
  const key = [a.name, a.modelLabel, a.task, st, p.compact].join('|');
  if (n.key !== key) {
    n.key = key;
    n.lbl.replaceChildren(
      el('span', { class: 'nm', text: a.isMain ? `${a.modelLabel} lead` : a.name, title: a.name }),
      ...(p.compact ? [] : [el('span', { class: 'meta' }, [`${a.modelLabel} · `, timeSpan(a)])]),
      el('span', { class: 'task', title: a.task }, [el('i'), a.isMain && st === 'waiting-you' ? 'Waiting for you' : a.task]),
    );
  }
}

function renderStage() {
  if (!snap) return;
  const act = snap.agents.filter((x) => !x.isMain && (['working', 'waiting', 'waiting-you'].includes(x.status) || (x.error && x.status !== 'done'))).length;
  const want = act > 6 ? (stage.clientWidth < 1000 ? 980 : 880) + (snap.agents.length > 14 ? 90 : 0) : 0;
  const cur = stage.style.minHeight;
  if (cur !== (want ? want + 'px' : '')) stage.style.minHeight = want ? want + 'px' : '';
  const W = stage.clientWidth, H = stage.clientHeight;
  if (!W || !H) return;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const agents = snap.agents;
  $('#empty').hidden = agents.length > 1;
  const L = layout(agents, W, H);
  const keep = new Set();

  gRings.replaceChildren();
  if (L.placed.length) {
    gRings.append(sv('ellipse', { class: 'ring', cx: L.cx, cy: L.cy, rx: L.rx, ry: L.ry }));
    if (L.two) gRings.append(sv('ellipse', { class: 'ring', cx: L.cx, cy: L.cy, rx: L.rx * 0.58, ry: L.ry * 0.58 }));
  }

  // lead
  if (L.lead) {
    keep.add(L.lead.id);
    let n = nodes.get(L.lead.id);
    if (!n) { n = makeNode(L.lead, 'lead'); nodes.set(L.lead.id, n); gNodes.append(n.g); }
    applyNode(n, L.lead, { x: L.cx, y: L.cy, s: 1.0 * L.ls, compact: false }, 'lead');
  }

  // ring + lines
  const lines = [], pulses = [];
  L.placed.forEach(({ a, x, y, s, compact }, i) => {
    keep.add(a.id);
    let n = nodes.get(a.id);
    if (n && n.kind !== 'ring') { n.g.remove(); nodes.delete(a.id); n = null; }
    if (!n) { n = makeNode(a, 'ring'); nodes.set(a.id, n); }
    gNodes.append(n.g);
    applyNode(n, a, { x, y, s, compact }, 'ring');
    const sx = L.cx, sy = L.cy - 14 * L.ls, ex = x, ey = y - 6 * s;
    const dx = ex - sx, dy = ey - sy, d = Math.hypot(dx, dy) || 1;
    const sgn = i % 2 ? 1 : -1, bend = 0.14 * d * sgn;
    const qx = (sx + ex) / 2 - (dy / d) * bend, qy = (sy + ey) / 2 + (dx / d) * bend;
    const path = `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${qx.toFixed(1)} ${qy.toFixed(1)} ${ex.toFixed(1)} ${ey.toFixed(1)}`;
    const st = dispStatus(a);
    lines.push(sv('path', { class: 'link l-' + st, d: path }));
    if (st === 'working' && !reduceMotion.matches) {
      [0, 1].forEach((k) => {
        const c = sv('circle', { class: 'pulse', r: 3 });
        const am = sv('animateMotion', { path, dur: (2.4 + (i % 3) * 0.3) + 's', begin: (k * 1.2 + (i % 4) * 0.25) + 's', repeatCount: 'indefinite' });
        c.append(am); pulses.push(c);
      });
    }
  });
  gLines.replaceChildren(...lines);
  gPulse.replaceChildren(...pulses);

  // dock
  gDock.replaceChildren();
  if (L.dock.length) {
    const rowsN = Math.min(2, Math.ceil((L.dock.length + (L.more ? 1 : 0)) / L.per));
    gDock.append(sv('rect', { class: 'dockbg', x: 12, y: L.dockTop, width: W - 24, height: rowsN * 84 + 4, rx: 12 }));
    const cellW = (W - 40) / L.per;
    L.dock.forEach((a, i) => {
      keep.add(a.id);
      const r = Math.floor(i / L.per), c = i % L.per;
      let n = nodes.get(a.id);
      if (n && n.kind !== 'dock') { n.g.remove(); nodes.delete(a.id); n = null; }
      if (!n) { n = makeNode(a, 'dock'); nodes.set(a.id, n); }
      gNodes.append(n.g);
      applyNode(n, a, { x: 20 + cellW * (c + 0.5), y: L.dockTop + 34 + r * 82, s: 0.34 }, 'dock');
    });
    if (L.more) {
      const i = L.dock.length, r = Math.floor(i / L.per), c = i % L.per;
      const t = sv('text', { class: 'more', x: 20 + cellW * (c + 0.5), y: L.dockTop + 40 + r * 82, 'text-anchor': 'middle' });
      t.textContent = `+${L.more} more`; gDock.append(t);
    }
  }
  for (const [id, n] of nodes) if (!keep.has(id)) { n.g.remove(); nodes.delete(id); }
}

// ---------- panels ----------
function renderKpis() {
  const t = snap.totals, k = $('#kpis');
  if (!t) { k.replaceChildren(); return; }
  const item = (label, value, small, cls = '') => el('div', { class: 'kpi ' + cls }, [el('dt', { text: label }), el('dd', {}, [value, small ? el('small', { text: small }) : null])]);
  k.replaceChildren(
    item('Estimated API cost', costStr(t.cost, t.costState), '', 'wide'),
    item('Tokens in', fmtTok(t.in), 'incl. cache'),
    item('Tokens out', fmtTok(t.out)),
    item('Cache hit', t.cacheHitPct == null ? '-' : t.cacheHitPct.toFixed(0) + '%'),
    item('Working now', String(t.working), `of ${t.subagents + 1}`),
    el('div', { class: 'kpi wide' }, [el('dt', { text: 'Session time' }), el('dd', {}, [timeSpan({ startTs: snap.session.startTs, endTs: 0 })])]),
  );
}

function renderModels() {
  const box = $('#models');
  const ms = snap.byModel;
  if (!ms.length) { box.replaceChildren(el('p', { class: 'none', text: 'No usage yet.' })); return; }
  const max = Math.max(0.0001, ...ms.map((m) => m.cost || 0));
  box.replaceChildren(...ms.map((m) => {
    const unk = m.costState === 'unknown';
    return el('div', { class: 'mrow' }, [
      el('div', { class: 'mh' }, [el('span', { text: m.label }), el('span', { text: `${costStr(m.cost, m.costState)} · ${fmtTok(m.tokens)} tok` })]),
      el('div', { class: 'bar-t' }, [el('div', { class: 'bar-f' + (unk ? ' unk' : ''), style: `width:${unk ? 100 : ((m.cost || 0) / max) * 100}%` })]),
    ]);
  }));
}

function renderTable() {
  const tb = $('#agents tbody');
  const rows = snap.agents.slice().sort((a, b) => (b.isMain ? 1 : 0) - (a.isMain ? 1 : 0) || ((a.status === 'working' ? 0 : 1) - (b.status === 'working' ? 0 : 1)) || b.startTs - a.startTs);
  tb.replaceChildren(...rows.map((a) => {
    const st = dispStatus(a);
    const tr = el('tr', { class: selected === a.id ? 'sel' : '' });
    tr.append(
      el('td', {}, [el('span', { class: 'st' }, [el('i', { class: 'dot ' + dotClass(st) }), WORD[st]])]),
      el('td', {}, [el('button', { class: 'rowbtn', type: 'button', title: a.name, 'aria-label': `Show details for ${a.name}`, text: a.isMain ? 'Lead session' : a.name })]),
      el('td', { text: a.modelLabel }),
      el('td', { class: 'cell-trunc', title: a.task, text: a.task }),
      el('td', { class: 'num', text: `${fmtTok(a.tokens.in)} / ${fmtTok(a.tokens.out)}` }),
      el('td', { class: 'num', text: costStr(a.cost, a.costState) }),
      el('td', { class: 'num' }, [timeSpan(a)]),
    );
    tr.querySelector('button').addEventListener('click', () => select(a.id));
    return tr;
  }));
}

function renderFeed() {
  const ol = $('#feed');
  if (!snap.feed.length) { ol.replaceChildren(el('li', {}, [el('span'), el('span'), el('span', { class: 'none', text: 'Nothing yet.' })])); return; }
  ol.replaceChildren(...snap.feed.map((f) => el('li', {}, [
    el('time', { text: clock(f.t) }), el('span', { class: 'who', title: f.agent, text: f.agent }), el('span', { class: 'what', text: f.text }),
  ])));
}

function renderDetail() {
  const d = $('#detail');
  const a = selected && snap.agents.find((x) => x.id === selected);
  if (!a) { d.hidden = true; return; }
  const st = dispStatus(a);
  d.hidden = false;
  const close = el('button', { class: 'close', type: 'button', 'aria-label': 'Close details', text: '×' });
  close.addEventListener('click', () => select(null));
  const row = (k, v) => [el('dt', { text: k }), el('dd', {}, [v])];
  d.replaceChildren(
    close,
    el('h3', { text: a.isMain ? 'Lead session' : a.name }),
    el('div', { class: 'st muted' }, [el('i', { class: 'dot ' + dotClass(st) }), `${WORD[st]}${a.agentType ? ' · ' + a.agentType : ''}`]),
    el('dl', {}, [
      ...row('Model', a.modelLabel), ...row('Role', a.role), ...row('Current task', a.task),
      ...row('Elapsed', timeSpan(a)), ...row('Tokens in / out', `${fmtTok(a.tokens.in)} / ${fmtTok(a.tokens.out)}`),
      ...row('Estimated cost', costStr(a.cost, a.costState)), ...(a.errors ? row('Tool errors', String(a.errors)) : []),
    ]),
    el('h4', { text: 'Recent actions' }),
    el('ol', {}, a.recent.length ? a.recent.map((r) => el('li', {}, [el('time', { text: clock(r.t) }), el('span', { text: r.text })])) : [el('li', {}, [el('span'), el('span', { class: 'none', text: 'No actions yet.' })])]),
  );
}

function select(id) {
  selected = id === selected ? null : id;
  if (snap) { renderDetail(); renderTable(); for (const [i, n] of nodes) { n.g.classList.toggle('selected', i === selected); n.g.setAttribute('aria-pressed', String(i === selected)); } }
}

function renderAll() {
  if (!snap) return;
  if (!snap.session) {
    $('#sessionLine').textContent = 'No Claude Code session found';
    $('#empty').hidden = false; $('#kpis').replaceChildren(); return;
  }
  const lead = snap.agents[0];
  $('#sessionLine').textContent = `Session ${snap.session.id} · started ${clock(snap.session.startTs)} · ${lead.status === 'waiting-you' ? 'lead is waiting for you' : 'lead is ' + WORD[dispStatus(lead)].toLowerCase()}`;
  renderKpis(); renderModels(); renderTable(); renderFeed(); renderDetail(); renderStage();
}

function tickClock() {
  for (const e of document.querySelectorAll('.t[data-s]')) {
    const s = +e.dataset.s, en = e.dataset.e ? +e.dataset.e : nowMs();
    e.textContent = fmtDur(en - s);
  }
}
setInterval(tickClock, 1000);

// ---------- connection ----------
function setConn(on) {
  connected = on;
  const c = $('#conn');
  c.className = 'pill ' + (on ? 'pill-on' : 'pill-off');
  c.lastElementChild.textContent = on ? 'Live' : 'Disconnected';
  $('#offline').hidden = on;
}
function connect() {
  const es = new EventSource('/events');
  es.onopen = () => setConn(true);
  es.onmessage = (m) => {
    try { snap = JSON.parse(m.data); } catch { return; }
    offset = snap.now - Date.now();
    if (!connected) setConn(true);
    renderAll();
  };
  es.onerror = () => {
    setConn(false);
    if (es.readyState === EventSource.CLOSED) { es.close(); setTimeout(connect, 2000); }
  };
}
setConn(false); $('#conn').lastElementChild.textContent = 'Connecting'; $('#offline').hidden = true;
connect();

// ---------- theme / resize / keys ----------
const themeBtn = $('#themeBtn');
function setTheme(t) {
  document.documentElement.dataset.theme = t;
  themeBtn.setAttribute('aria-pressed', String(t === 'light'));
  themeBtn.textContent = t === 'light' ? 'Dark theme' : 'Light theme';
  themeBtn.setAttribute('aria-label', t === 'light' ? 'Switch to dark theme' : 'Switch to light theme');
  try { localStorage.setItem('am-theme', t); } catch {}
}
let saved = null; try { saved = localStorage.getItem('am-theme'); } catch {}
setTheme(saved === 'light' ? 'light' : 'dark');
themeBtn.addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light'));
new ResizeObserver(() => renderStage()).observe(stage);
reduceMotion.addEventListener('change', renderStage);
addEventListener('keydown', (e) => { if (e.key === 'Escape' && selected) select(null); });
