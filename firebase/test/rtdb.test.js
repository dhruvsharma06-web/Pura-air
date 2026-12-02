const { test, before, after, beforeEach } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const { initializeTestEnvironment, assertSucceeds, assertFails } = require('@firebase/rules-unit-testing');
const { ref, get, set, update, remove } = require('firebase/database');

let env;
const A = 'devA', B = 'devB', UA = 'uidA', UB = 'uidB', APP = 'appUser';
const dev = (uid) => env.authenticatedContext(uid, { firebase: { sign_in_provider: 'password' } }).database();
const anon = () => env.authenticatedContext('anon1', { firebase: { sign_in_provider: 'anonymous' } }).database();
const noauth = () => env.unauthenticatedContext().database();

before(async () => {
  env = await initializeTestEnvironment({
    projectId: 'demo-pura-air',
    database: { rules: fs.readFileSync(path.join(__dirname, '..', 'database.rules.json'), 'utf8'), host: '127.0.0.1', port: 9100 },
  });
});
after(async () => { await env.cleanup(); });
beforeEach(async () => {
  await env.clearDatabase();
  await env.withSecurityRulesDisabled(async (c) => {
    const d = c.database();
    await set(ref(d, 'device_accounts'), { [A]: UA, [B]: UB });
    await set(ref(d, `devices/${A}/forecast`), { aqi_10min: 50, aqi_30min: 60, calculated_at: 1, fan: true, mist: false });
    await set(ref(d, `devices/${A}/controls`), { mode: 'SMART', source: 'device', updated_at: 1 });
  });
});

const sensors = { co2: 700, temperature: 28.4, humidity: 60, pm1: 10, pm25: 30, pm10: 50, mq135_raw: 1800, counter: 5, timestamp: 12345 };

test('device account writes its own sensors/state/status', async () => {
  const d = dev(UA);
  await assertSucceeds(set(ref(d, `devices/${A}/sensors`), sensors));
  await assertSucceeds(set(ref(d, `devices/${A}/state`), { ...sensors, fan: true, mist: false, mode: 'SMART' }));
  await assertSucceeds(set(ref(d, `devices/${A}/status`), { online: true, lastSeen: 999, firmware: '2.0.0' }));
});
test('device account writes controls (valid) and reads controls/forecast', async () => {
  const d = dev(UA);
  await assertSucceeds(set(ref(d, `devices/${A}/controls`), { mode: 'ECO', source: 'device', updated_at: 5 }));
  await assertSucceeds(get(ref(d, `devices/${A}/controls`)));
  await assertSucceeds(get(ref(d, `devices/${A}/forecast`)));
});
test('controls validation: bad mode, source, extra field, missing field', async () => {
  const d = dev(UA); const r = ref(d, `devices/${A}/controls`);
  await assertFails(set(r, { mode: 'MANUAL', source: 'device', updated_at: 5 }));
  await assertFails(set(r, { mode: 'ECO', source: 'app', updated_at: 5 }));
  await assertFails(set(r, { mode: 'ECO', source: 'device', updated_at: 'x' }));
  await assertFails(set(r, { mode: 'ECO', source: 'device', updated_at: 5, extra: 1 }));
  await assertFails(set(r, { mode: 'ECO', source: 'device' }));
});
test('nobody writes forecast, not even the device account', async () => {
  await assertFails(set(ref(dev(UA), `devices/${A}/forecast`), { aqi_10min: 1 }));
  await assertFails(set(ref(anon(), `devices/${A}/forecast`), { aqi_10min: 1 }));
});
test('device A cannot touch device B', async () => {
  const d = dev(UA);
  await assertFails(set(ref(d, `devices/${B}/sensors`), sensors));
  await assertFails(set(ref(d, `devices/${B}/state`), { fan: true }));
  await assertFails(set(ref(d, `devices/${B}/status`), { online: true }));
  await assertFails(set(ref(d, `devices/${B}/controls`), { mode: 'ECO', source: 'device', updated_at: 5 }));
  await assertFails(get(ref(d, `devices/${B}/controls`)));
  await assertFails(get(ref(d, `devices/${B}/forecast`)));
});
test('anonymous and unauthenticated denied everything', async () => {
  for (const d of [anon(), noauth()]) {
    await assertFails(set(ref(d, `devices/${A}/sensors`), sensors));
    await assertFails(set(ref(d, `devices/${A}/status`), { online: true }));
    await assertFails(set(ref(d, `devices/${A}/controls`), { mode: 'ECO', source: 'device', updated_at: 5 }));
    await assertFails(get(ref(d, `devices/${A}/controls`)));
    await assertFails(get(ref(d, `devices/${A}/forecast`)));
    await assertFails(get(ref(d, 'device_accounts')));
  }
});
test('anonymous denied even if its uid equals the device account', async () => {
  await env.withSecurityRulesDisabled(async (c) => { await set(ref(c.database(), `device_accounts/${A}`), 'anon1'); });
  await assertFails(set(ref(anon(), `devices/${A}/sensors`), sensors));
  await assertFails(get(ref(anon(), `devices/${A}/controls`)));
});
test('signed-in app user denied everything', async () => {
  const d = dev(APP);
  await assertFails(set(ref(d, `devices/${A}/sensors`), sensors));
  await assertFails(set(ref(d, `devices/${A}/controls`), { mode: 'ECO', source: 'device', updated_at: 5 }));
  await assertFails(get(ref(d, `devices/${A}/controls`)));
  await assertFails(get(ref(d, `devices/${A}/forecast`)));
  await assertFails(get(ref(d, `devices/${A}/sensors`)));
  await assertFails(get(ref(d, 'devices')));
  await assertFails(get(ref(d, '/')));
});
test('device account cannot read sensors/state/status or root', async () => {
  const d = dev(UA);
  await assertFails(get(ref(d, `devices/${A}/sensors`)));
  await assertFails(get(ref(d, '/')));
});
test('device_accounts not readable or writable by clients', async () => {
  for (const d of [dev(UA), dev(APP)]) {
    await assertFails(get(ref(d, 'device_accounts')));
    await assertFails(set(ref(d, `device_accounts/${A}`), APP));
    await assertFails(set(ref(d, `device_accounts/new`), APP));
  }
});
test('out-of-range values and wrong types denied', async () => {
  const r = ref(dev(UA), `devices/${A}/sensors`);
  for (const bad of [{ co2: 20000 }, { co2: -1 }, { temperature: 200 }, { humidity: 101 }, { pm25: 5000 }, { pm10: 2001 }, { mq135_raw: 9999 }, { counter: -3 }, { pm25: '30' }]) {
    await assertFails(set(r, { ...sensors, ...bad }));
  }
  await assertFails(set(ref(dev(UA), `devices/${A}/state`), { fan: 'yes' }));
  await assertFails(set(ref(dev(UA), `devices/${A}/state`), { mode: 'MANUAL' }));
  await assertFails(set(ref(dev(UA), `devices/${A}/status`), { online: 'true' }));
});
test('extra fields and extra paths denied', async () => {
  const d = dev(UA);
  await assertFails(set(ref(d, `devices/${A}/sensors`), { ...sensors, evil: 1 }));
  await assertFails(set(ref(d, `devices/${A}/state`), { fan: true, evil: 1 }));
  await assertFails(set(ref(d, `devices/${A}/status`), { online: true, evil: 1 }));
  await assertFails(set(ref(d, `devices/${A}/other`), { x: 1 }));
  await assertFails(set(ref(d, `devices/${A}/sensors`), 5));
  await assertFails(set(ref(d, 'random/path'), { x: 1 }));
});
