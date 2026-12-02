// Pure logic for the agent monitor: pricing, dedupe, status, labels, tailing.
import fs from 'node:fs';
import path from 'node:path';

// ---------- pricing (USD per 1M tokens: input, output, cache read) ----------
export const PRICES = {
  'opus-5-5': { in: 4, out: 20, cr: 0.2 },
  'sonnet-5-5': { in: 2, out: 10, cr: 0.1 },
  'sonnet-5': { in: 2, out: 10, cr: 0.2 },
  'haiku-5-5': { in: 0.1, out: 0.5, cr: 0.01, long: { in: 0.5, out: 2.5, cr: 0.05 } }, // cache read 0.1x is an assumption
  'haiku-4-5': { in: 1, out: 5, cr: 0.1 },
  'opus-5': { in: 5, out: 25, cr: 0.5 },
  'fable-5-2': { in: 8, out: 40, cr: 0.2 },
};
const LONG_PROMPT = 100_000;

export function normModel(model) {
  if (!model || typeof model !== 'string') return null;
  let m = model.toLowerCase().replace(/\[.*?\]/g, '').replace(/-\d{8}$/, '').replace(/^claude-/, '');
  return m || null;
}

export function priceFor(model) {
  const m = normModel(model);
  if (!m) return null;
  if (PRICES[m]) return PRICES[m];
  if (/^opus-4(-\d+)?$/.test(m)) return PRICES['opus-5'];
  return null;
}

export function modelLabel(model) {
  const m = normModel(model);
  if (!m) return 'unknown';
  const r = /^(opus|sonnet|haiku|fable)-(\d+)(?:-(\d+))?/.exec(m);
  if (!r) return m.slice(0, 24);
  return r[1][0].toUpperCase() + r[1].slice(1) + ' ' + r[2] + (r[3] ? '.' + r[3] : '');
}

export function tierOf(model) {
  const m = normModel(model) || '';
  if (m.startsWith('opus') || m.startsWith('fable')) return 'large';
  if (m.startsWith('haiku')) return 'small';
  return 'medium';
}

// usage: {in, cc5, cc1, cr, out}  -> USD or null (unknown model)
export function costOf(u, model) {
  let p = priceFor(model);
  if (!p) return null;
  const prompt = u.in + u.cc5 + u.cc1 + u.cr;
  if (p.long && prompt > LONG_PROMPT) p = p.long;
  return (u.in * p.in + u.cc5 * 1.25 * p.in + u.cc1 * 2 * p.in + u.cr * p.cr + u.out * p.out) / 1e6;
}

// ---------- usage extraction / dedupe by message.id ----------
export function usageFrom(usage) {
  const g = (v) => (Number.isFinite(v) ? v : 0);
  const u = usage || {};
  const cc = u.cache_creation || null;
  let cc5 = 0, cc1 = 0;
  if (cc && (cc.ephemeral_5m_input_tokens != null || cc.ephemeral_1h_input_tokens != null)) {
    cc5 = g(cc.ephemeral_5m_input_tokens);
    cc1 = g(cc.ephemeral_1h_input_tokens);
  } else {
    cc5 = g(u.cache_creation_input_tokens);
  }
  return { in: g(u.input_tokens), cc5, cc1, cr: g(u.cache_read_input_tokens), out: g(u.output_tokens) };
}

// One API response spans several transcript lines sharing message.id: count once, keep max.
export function mergeUsage(map, id, model, usage) {
  const u = usageFrom(usage);
  const prev = map.get(id);
  if (!prev) { map.set(id, { model, ...u }); return; }
  for (const k of ['in', 'cc5', 'cc1', 'cr', 'out']) prev[k] = Math.max(prev[k], u[k]);
  if (model) prev.model = model;
}

export function summarize(map) {
  const t = { in: 0, cc5: 0, cc1: 0, cr: 0, out: 0, cost: 0, known: 0, unknown: 0, byModel: new Map() };
  for (const m of map.values()) {
    t.in += m.in; t.cc5 += m.cc5; t.cc1 += m.cc1; t.cr += m.cr; t.out += m.out;
    const c = costOf(m, m.model);
    const key = normModel(m.model) || 'unknown';
    let b = t.byModel.get(key);
    if (!b) t.byModel.set(key, (b = { model: m.model, cost: 0, known: 0, unknown: 0, tokens: 0 }));
    b.tokens += m.in + m.cc5 + m.cc1 + m.cr + m.out;
    if (c == null) { t.unknown++; b.unknown++; } else { t.cost += c; t.known++; b.cost += c; b.known++; }
  }
  return t;
}
export function costState(known, unknown) {
  if (unknown === 0) return 'ok';
  return known === 0 ? 'unknown' : 'partial';
}

// ---------- status ----------
export const WORKING_MS = 25_000, WAITING_MS = 5 * 60_000, PENDING_MAX_MS = 10 * 60_000;
// a: {isMain, metaFinished, endTurn, lastTs, pendingBusy, pendingAgents}
export function statusOf(a, now) {
  const age = now - a.lastTs;
  if (!a.isMain && (a.metaFinished || a.endTurn)) return 'done';
  if (a.isMain && a.endTurn) return 'waiting-you';
  if (a.pendingBusy > 0 && age < PENDING_MAX_MS) return 'working';
  if (a.pendingAgents > 0 && age < PENDING_MAX_MS) return age < WORKING_MS ? 'working' : 'waiting';
  if (age < WORKING_MS) return 'working';
  if (age < WAITING_MS) return 'waiting';
  return 'stale';
}

// ---------- labels (short, scrubbed; never prompt text, file contents or commands) ----------
export function scrub(s) {
  return String(s)
    .replace(/[\w.+-]+@[\w-]+\.[\w.-]+/g, '[email]')
    .replace(/\b(sk|pk|ghp|gho|xox[a-z]|AKIA)[-_A-Za-z0-9]{12,}/g, '[secret]')
    .replace(/\b[A-Za-z0-9_\-]{32,}\b/g, '[secret]')
    .replace(/\s+/g, ' ')
    .trim();
}
export function clip(s, n = 80) {
  s = scrub(s);
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
}
const base = (p) => (typeof p === 'string' && p ? p.split(/[\\/]/).filter(Boolean).pop() : '');
export function toolLabel(name, input) {
  const i = input && typeof input === 'object' ? input : {};
  const f = base(i.file_path || i.path || i.notebook_path);
  switch (name) {
    case 'Edit': case 'MultiEdit': return clip('Editing ' + (f || 'file'));
    case 'Write': return clip('Writing ' + (f || 'file'));
    case 'Read': return clip('Reading ' + (f || 'file'));
    case 'NotebookEdit': return clip('Editing ' + (f || 'notebook'));
    case 'Bash': case 'PowerShell': return clip(typeof i.description === 'string' && i.description ? i.description : 'Running a command');
    case 'Agent': case 'Task': return clip('Delegating: ' + (typeof i.description === 'string' ? i.description : 'subagent'));
    case 'Grep': case 'Glob': return 'Searching files';
    case 'WebFetch': return 'Fetching a web page';
    case 'WebSearch': return 'Searching the web';
    case 'TodoWrite': return 'Updating task list';
    default:
      if (typeof name === 'string' && name.startsWith('mcp__')) return clip('Tool: ' + name.split('__').pop());
      return clip(String(name || 'Tool'));
  }
}

// ---------- role by description keywords ----------
export function roleFor(description, agentType) {
  const s = ((description || '') + ' ' + (agentType || '')).toLowerCase();
  const has = (re) => re.test(s);
  if (has(/review|audit|critique|security|inspect/)) return 'reviewer';
  if (has(/\btests?\b|testing|\bqa\b|verify|validat|e2e|playwright/)) return 'tester';
  if (has(/design|css|style|visual|brand|mockup|palette|illustrat/)) return 'designer';
  if (has(/docs?\b|documentation|lookup|research|search|explor|readme|summar/)) return 'docs';
  if (has(/data|analytic|metric|chart|sql|report|dashboard|stat|cost/)) return 'data';
  if (has(/backend|server|api\b|database|\bdb\b|infra|deploy|endpoint|pipeline|plan|architect/)) return 'backend';
  return 'coder';
}

// ---------- incremental file tail (byte offsets, tolerant of partial last line) ----------
export class Tail {
  constructor(file) { this.file = file; this.offset = 0; this.carry = Buffer.alloc(0); }
  read() {
    let st;
    try { st = fs.statSync(this.file); } catch { return []; }
    if (st.size < this.offset) { this.offset = 0; this.carry = Buffer.alloc(0); }
    if (st.size === this.offset) return [];
    const out = [];
    let fd;
    try { fd = fs.openSync(this.file, 'r'); } catch { return []; }
    try {
      while (this.offset < st.size) {
        const n = Math.min(4 * 1024 * 1024, st.size - this.offset);
        const buf = Buffer.alloc(n);
        const got = fs.readSync(fd, buf, 0, n, this.offset);
        if (got <= 0) break;
        this.offset += got;
        let data = Buffer.concat([this.carry, buf.subarray(0, got)]);
        let start = 0, nl;
        while ((nl = data.indexOf(10, start)) !== -1) {
          const line = data.toString('utf8', start, nl).trim();
          start = nl + 1;
          if (line) out.push(line);
        }
        this.carry = Buffer.from(data.subarray(start));
      }
    } finally { fs.closeSync(fd); }
    return out;
  }
}

// ---------- agent state ----------
export class AgentState {
  constructor({ id, file, isMain, meta }) {
    this.id = id; this.isMain = isMain; this.meta = meta || null;
    this.tail = new Tail(file);
    this.msgs = new Map();
    this.pending = new Map(); // tool_use_id -> name
    this.toolNames = new Map();
    this.startTs = 0; this.lastTs = 0; this.endTs = 0;
    this.endTurn = false; this.error = false; this.model = null;
    this.task = ''; this.recent = []; this.errors = 0; this.dirty = true; this._sum = null;
    this.mtime = 0;
  }
  poll() {
    const lines = this.tail.read();
    for (const l of lines) {
      let o; try { o = JSON.parse(l); } catch { continue; }
      this.ingest(o);
    }
    if (!this.lastTs) { try { this.lastTs = fs.statSync(this.tail.file).mtimeMs; } catch {} }
    return lines.length;
  }
  log(ts, text) {
    const last = this.recent[this.recent.length - 1];
    if (last && last.text === text && ts - last.t < 5000) return;
    this.recent.push({ t: ts, text });
    if (this.recent.length > 60) this.recent.shift();
  }
  ingest(o) {
    const ts = Date.parse(o.timestamp);
    const t = Number.isFinite(ts) ? ts : this.lastTs || Date.now();
    if (o.type !== 'assistant' && o.type !== 'user') return;
    if (!this.startTs) this.startTs = t;
    if (t > this.lastTs) this.lastTs = t;
    this.endTs = t;
    const m = o.message || {};
    if (o.type === 'assistant') {
      if (m.model && m.model !== '<synthetic>') {
        this.model = m.model;
        const id = m.id || o.requestId || o.uuid;
        if (id) { mergeUsage(this.msgs, id, m.model, m.usage); this.dirty = true; }
      }
      this.endTurn = m.stop_reason === 'end_turn';
      let sawTool = false;
      for (const b of Array.isArray(m.content) ? m.content : []) {
        if (b.type === 'tool_use') {
          sawTool = true;
          const label = toolLabel(b.name, b.input);
          this.pending.set(b.id, b.name);
          this.toolNames.set(b.id, b.name);
          this.task = label; this.error = false;
          this.log(t, label);
        } else if (b.type === 'thinking' && !sawTool) {
          this.task = 'Thinking'; this.log(t, 'Thinking');
        } else if (b.type === 'text' && !sawTool && b.text) {
          this.task = 'Writing a reply'; this.log(t, 'Writing a reply');
        }
      }
    } else {
      this.endTurn = false;
      const c = m.content;
      let isResult = false;
      if (Array.isArray(c)) {
        for (const b of c) {
          if (b.type === 'tool_result') {
            isResult = true;
            this.pending.delete(b.tool_use_id);
            if (b.is_error) { this.error = true; this.errors++; this.log(t, 'Tool error: ' + (this.toolNames.get(b.tool_use_id) || 'tool')); }
            else this.error = false;
          }
        }
      }
      if (!isResult && this.isMain && !o.isMeta) { this.task = 'Reading your message'; this.log(t, 'New message from you'); }
    }
  }
  counts() {
    let busy = 0, agents = 0;
    for (const n of this.pending.values()) (n === 'Agent' || n === 'Task' ? agents++ : busy++);
    return { busy, agents };
  }
  summary() {
    if (this.dirty || !this._sum) { this._sum = summarize(this.msgs); this.dirty = false; }
    return this._sum;
  }
}
