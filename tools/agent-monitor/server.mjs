// Local live dashboard for Claude Code agents. Zero dependencies. Read-only on transcripts.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  AgentState, statusOf, roleFor, modelLabel, tierOf, costState, clip,
} from './lib.mjs';

const PORT = +(process.env.AGENT_MONITOR_PORT || 4600), HOST = '127.0.0.1';
const ROOT = path.dirname(fileURLToPath(import.meta.url));
const PROJECT_DIR = process.env.AGENT_MONITOR_DIR || 'C:\\Users\\maste\\.claude\\projects\\c--Users-maste-Pura-Air';

let session = null; // {id, main, subs: Map, metaMtime: Map}

function newestSession() {
  let best = null;
  try {
    for (const f of fs.readdirSync(PROJECT_DIR)) {
      if (!f.endsWith('.jsonl')) continue;
      const p = path.join(PROJECT_DIR, f);
      const m = fs.statSync(p).mtimeMs;
      if (!best || m > best.m) best = { id: f.slice(0, -6), p, m };
    }
  } catch {}
  return best;
}

function readMeta(file) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return null; }
}

function refresh() {
  const n = newestSession();
  if (!n) { session = null; return; }
  if (!session || session.id !== n.id) {
    session = { id: n.id, main: new AgentState({ id: 'main', file: n.p, isMain: true }), subs: new Map(), metaMtime: new Map() };
  }
  session.main.poll();
  const subDir = path.join(PROJECT_DIR, session.id, 'subagents');
  let files = [];
  try { files = fs.readdirSync(subDir); } catch {}
  for (const f of files) {
    const m = /^agent-(.+)\.jsonl$/.exec(f);
    if (!m) continue;
    let a = session.subs.get(m[1]);
    if (!a) { a = new AgentState({ id: m[1], file: path.join(subDir, f), isMain: false }); session.subs.set(m[1], a); }
    const mp = path.join(subDir, `agent-${m[1]}.meta.json`);
    try {
      const mt = fs.statSync(mp).mtimeMs;
      if (session.metaMtime.get(m[1]) !== mt) { session.metaMtime.set(m[1], mt); a.meta = readMeta(mp); }
    } catch { /* missing meta: handled gracefully */ }
    a.poll();
  }
}

function tokensOf(s) {
  return { in: s.in + s.cc5 + s.cc1, out: s.out, cacheRead: s.cr, cacheWrite: s.cc5 + s.cc1, fresh: s.in };
}

function build() {
  const now = Date.now();
  if (!session) return { now, session: null, agents: [], totals: null, byModel: [], feed: [] };
  const all = [session.main, ...session.subs.values()];
  const agents = [];
  const byModel = new Map();
  let T = { in: 0, out: 0, cr: 0, cw: 0, fresh: 0, cost: 0, known: 0, unknown: 0 };
  for (const a of all) {
    const s = a.summary();
    const { busy, agents: pa } = a.counts();
    const metaFinished = a.meta ? a.meta.finished === true : false;
    const status = statusOf({ isMain: a.isMain, metaFinished, endTurn: a.endTurn, lastTs: a.lastTs, pendingBusy: busy, pendingAgents: pa }, now);
    const metaModel = a.meta && typeof a.meta.model === 'string' ? a.meta.model : null;
    const model = a.model || null;
    const desc = a.isMain ? 'Lead session' : clip((a.meta && a.meta.description) || (a.meta && a.meta.agentType) || ('agent ' + a.id.slice(0, 6)), 60);
    const tk = tokensOf(s);
    T.in += tk.in; T.out += tk.out; T.cr += s.cr; T.cw += tk.cacheWrite; T.fresh += s.in; T.cost += s.cost; T.known += s.known; T.unknown += s.unknown;
    for (const [k, b] of s.byModel) {
      let x = byModel.get(k);
      if (!x) byModel.set(k, (x = { model: b.model, cost: 0, known: 0, unknown: 0, tokens: 0 }));
      x.cost += b.cost; x.known += b.known; x.unknown += b.unknown; x.tokens += b.tokens;
    }
    agents.push({
      id: a.id, isMain: a.isMain, name: desc,
      agentType: a.meta && a.meta.agentType ? clip(a.meta.agentType, 30) : null,
      role: a.isMain ? 'lead' : roleFor(a.meta && a.meta.description, a.meta && a.meta.agentType),
      model, modelLabel: model ? modelLabel(model) : (metaModel ? clip(metaModel, 20) : 'pending'),
      tier: model ? tierOf(model) : tierOf(metaModel),
      status, task: a.task || (status === 'done' ? 'Finished' : 'Starting'),
      error: a.error && status !== 'done', errors: a.errors,
      startTs: a.startTs || a.lastTs, lastTs: a.lastTs, endTs: status === 'done' ? a.endTs : null,
      spawnDepth: a.meta && Number.isFinite(a.meta.spawnDepth) ? a.meta.spawnDepth : (a.isMain ? 0 : 1),
      tokens: { in: tk.in, out: tk.out, cacheRead: s.cr },
      cost: s.unknown && !s.known ? null : s.cost, costState: costState(s.known, s.unknown),
      recent: a.recent.slice(-14).reverse(),
    });
  }
  const feed = [];
  for (const a of all) {
    const nm = a.isMain ? 'Lead' : clip((a.meta && a.meta.description) || 'agent', 40);
    for (const r of a.recent) feed.push({ t: r.t, agent: nm, id: a.id, text: r.text });
  }
  feed.sort((x, y) => y.t - x.t);
  const cacheDen = T.fresh + T.cw + T.cr;
  return {
    now,
    session: { id: session.id.slice(0, 8), startTs: session.main.startTs, status: agents[0].status },
    agents,
    totals: {
      in: T.in, out: T.out, cacheRead: T.cr,
      cacheHitPct: cacheDen ? (T.cr / cacheDen) * 100 : null,
      cost: T.known ? T.cost : null, costState: costState(T.known, T.unknown),
      working: agents.filter((x) => x.status === 'working').length,
      subagents: agents.length - 1,
    },
    byModel: [...byModel.values()].map((b) => ({
      model: b.model, label: b.model ? modelLabel(b.model) : 'unknown', tokens: b.tokens,
      cost: b.known ? b.cost : null, costState: costState(b.known, b.unknown),
    })).sort((a, b) => (b.cost || 0) - (a.cost || 0)),
    feed: feed.slice(0, 60),
  };
}

// ---------- HTTP ----------
const clients = new Set();
let lastJson = '';
function snapshot() { refresh(); return build(); }
const strip = (s) => JSON.stringify({ ...s, now: 0 });

const MIME = { '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8' };
const STATIC = { '/': 'index.html', '/index.html': 'index.html', '/style.css': 'style.css', '/app.js': 'app.js', '/robots.js': 'robots.js' };
const SEC = {
  'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
  'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'",
};

const server = http.createServer((req, res) => {
  const host = (req.headers.host || '').toLowerCase();
  if (host !== `127.0.0.1:${PORT}` && host !== `localhost:${PORT}`) { res.writeHead(403); return res.end('forbidden'); }
  const url = new URL(req.url, 'http://x').pathname;
  if (req.method !== 'GET') { res.writeHead(405); return res.end(); }
  if (url === '/api/state') {
    res.writeHead(200, { ...SEC, 'Content-Type': 'application/json; charset=utf-8' });
    return res.end(JSON.stringify(snapshot()));
  }
  if (url === '/events') {
    res.writeHead(200, { ...SEC, 'Content-Type': 'text/event-stream', Connection: 'keep-alive' });
    res.write('retry: 2000\n\n');
    const snap = snapshot(); lastJson = strip(snap);
    res.write(`data: ${JSON.stringify(snap)}\n\n`);
    clients.add(res);
    req.on('close', () => clients.delete(res));
    return;
  }
  if (url === '/favicon.ico') { res.writeHead(204); return res.end(); }
  const f = STATIC[url];
  if (!f) { res.writeHead(404); return res.end('not found'); }
  fs.readFile(path.join(ROOT, 'public', f), (err, data) => {
    if (err) { res.writeHead(404); return res.end('not found'); }
    res.writeHead(200, { ...SEC, 'Content-Type': MIME[path.extname(f)] });
    res.end(data);
  });
});

let beat = 0;
setInterval(() => {
  if (!clients.size) return;
  let snap;
  try { snap = snapshot(); } catch (e) { console.error('tick failed:', e.message); return; }
  const j = strip(snap);
  if (j !== lastJson) {
    lastJson = j;
    const msg = `data: ${JSON.stringify(snap)}\n\n`;
    for (const c of clients) c.write(msg);
    beat = 0;
  } else if (++beat >= 15) {
    beat = 0;
    for (const c of clients) c.write(': keepalive\n\n');
  }
}, 1000);

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  server.listen(PORT, HOST, () => console.log(`agent-monitor on http://${HOST}:${PORT}`));
}
export { build, refresh };
