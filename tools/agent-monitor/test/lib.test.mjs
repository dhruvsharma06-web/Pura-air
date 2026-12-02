import test from 'node:test';
import assert from 'node:assert/strict';
import { mergeUsage, summarize, costOf, statusOf, toolLabel, priceFor, roleFor, AgentState } from '../lib.mjs';

const U = (o) => ({ input_tokens: 0, cache_creation_input_tokens: 0, cache_read_input_tokens: 0, output_tokens: 0, ...o });

test('dedupe by message.id keeps max output, counts once', () => {
  const m = new Map();
  mergeUsage(m, 'a', 'claude-opus-5-5', U({ input_tokens: 10, output_tokens: 5 }));
  mergeUsage(m, 'a', 'claude-opus-5-5', U({ input_tokens: 10, output_tokens: 120 }));
  mergeUsage(m, 'a', 'claude-opus-5-5', U({ input_tokens: 10, output_tokens: 40 }));
  mergeUsage(m, 'b', 'claude-opus-5-5', U({ input_tokens: 1, output_tokens: 2 }));
  assert.equal(m.size, 2);
  const s = summarize(m);
  assert.equal(s.out, 122);
  assert.equal(s.in, 11);
});

test('cost maths: opus 5.5 with 5m/1h cache writes', () => {
  const u = { in: 1_000_000, cc5: 1_000_000, cc1: 1_000_000, cr: 1_000_000, out: 1_000_000 };
  // 4 + 1.25*4 + 2*4 + 0.2 + 20
  assert.ok(Math.abs(costOf(u, 'claude-opus-5-5') - 37.2) < 1e-9);
});

test('cost maths: haiku 5.5 long prompt tier and unknown model', () => {
  const small = { in: 1_000_000, cc5: 0, cc1: 0, cr: 0, out: 1_000_000 };
  assert.ok(Math.abs(costOf(small, 'claude-haiku-5-5') - (0.5 + 2.5)) < 1e-9); // 1M prompt > 100K -> long rates
  const tiny = { in: 1000, cc5: 0, cc1: 0, cr: 0, out: 1000 };
  assert.ok(Math.abs(costOf(tiny, 'claude-haiku-5-5') - (0.0001 + 0.0005)) < 1e-9);
  assert.equal(costOf(tiny, 'claude-mystery-9'), null);
  assert.equal(priceFor('claude-opus-4-1-20250805').in, 5);
});

test('status rules', () => {
  const now = 1_000_000;
  const base = { isMain: false, metaFinished: false, endTurn: false, lastTs: now - 5000, pendingBusy: 0, pendingAgents: 0 };
  assert.equal(statusOf(base, now), 'working');
  assert.equal(statusOf({ ...base, lastTs: now - 60_000 }, now), 'waiting');
  assert.equal(statusOf({ ...base, lastTs: now - 400_000 }, now), 'stale');
  assert.equal(statusOf({ ...base, lastTs: now - 60_000, pendingBusy: 1 }, now), 'working');
  assert.equal(statusOf({ ...base, metaFinished: true }, now), 'done');
  assert.equal(statusOf({ ...base, endTurn: true }, now), 'done');
  assert.equal(statusOf({ ...base, isMain: true, endTurn: true }, now), 'waiting-you');
  assert.equal(statusOf({ ...base, isMain: true, lastTs: now - 60_000, pendingAgents: 2 }, now), 'waiting');
});

test('labels never leak commands or contents; roles by keyword', () => {
  assert.equal(toolLabel('Edit', { file_path: 'C:\\x\\engine.py', new_string: 'SECRET' }), 'Editing engine.py');
  assert.equal(toolLabel('Bash', { command: 'curl -H token=abc', description: 'Run tests' }), 'Run tests');
  assert.equal(toolLabel('Bash', { command: 'curl secret' }), 'Running a command');
  assert.equal(roleFor('Review the auth code'), 'reviewer');
  assert.equal(roleFor('Write unit tests'), 'tester');
});

test('AgentState: split lines dedupe, partial pending tool_use resolves', () => {
  const a = new AgentState({ id: 'x', file: 'nofile', isMain: false });
  const ts = '2026-01-01T00:00:00.000Z';
  const mk = (out, content, stop) => ({ type: 'assistant', timestamp: ts, message: { id: 'm1', model: 'claude-sonnet-5-5', stop_reason: stop, usage: U({ output_tokens: out }), content } });
  a.ingest(mk(3, [{ type: 'thinking' }], null));
  a.ingest(mk(30, [{ type: 'tool_use', id: 't1', name: 'Read', input: { file_path: '/a/b.js' } }], 'tool_use'));
  assert.equal(a.summary().out, 30);
  assert.equal(a.counts().busy, 1);
  assert.equal(a.task, 'Reading b.js');
  a.ingest({ type: 'user', timestamp: ts, message: { content: [{ type: 'tool_result', tool_use_id: 't1' }] } });
  assert.equal(a.counts().busy, 0);
  a.ingest({ ...mk(40, [{ type: 'text', text: 'ok' }], 'end_turn'), message: { ...mk(40, [{ type: 'text', text: 'ok' }], 'end_turn').message, id: 'm2' } });
  assert.equal(a.endTurn, true);
});
