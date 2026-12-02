const { test, before, after, beforeEach } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const {
  initializeTestEnvironment, assertSucceeds, assertFails,
} = require('@firebase/rules-unit-testing');
const {
  doc, getDoc, setDoc, updateDoc, deleteDoc, collection, getDocs, query, where, Timestamp,
} = require('firebase/firestore');

let env;
const PROJECT = 'demo-pura-air';
const OWNER = 'owner1', MEMBER = 'member1', STRANGER = 'stranger1';

const db = (uid) => env.authenticatedContext(uid, { firebase: { sign_in_provider: 'password' } }).firestore();
const anon = () => env.authenticatedContext('anon1', { firebase: { sign_in_provider: 'anonymous' } }).firestore();
const noauth = () => env.unauthenticatedContext().firestore();
const now = () => Timestamp.now();

before(async () => {
  const [host, port] = (process.env.FIRESTORE_EMULATOR_HOST || '127.0.0.1:8180').split(':');
  env = await initializeTestEnvironment({
    projectId: PROJECT,
    firestore: { rules: fs.readFileSync(path.join(__dirname, '..', 'firestore.rules'), 'utf8'), host, port: Number(port) },
  });
});
after(async () => { await env.cleanup(); });

async function seed() {
  await env.clearFirestore();
  await env.withSecurityRulesDisabled(async (ctx) => {
    const a = ctx.firestore();
    await setDoc(doc(a, 'devices/PA-001'), { name: 'Bed', room: 'bedroom', owner_uid: OWNER, member_uids: [OWNER, MEMBER], created_at: now() });
    await setDoc(doc(a, 'devices/PA-001/live/current'), { pm25: 10 });
    await setDoc(doc(a, 'devices/PA-001/history/h1'), { pm25: 10, ts: now() });
    await setDoc(doc(a, 'devices/PA-001/controls/c'), { mode: 'AUTO' });
    await setDoc(doc(a, 'device_secrets/PA-001'), { key_hash: 'x' });
    await setDoc(doc(a, 'share_codes/ABCD1234'), { device_id: 'PA-001' });
    await setDoc(doc(a, `users/${OWNER}`), { display_name: 'O', created_at: now() });
    await setDoc(doc(a, `users/${OWNER}/events/e1`), { title: 't' });
    await setDoc(doc(a, `users/${OWNER}/settings/alerts`), { enabled: true });
    await setDoc(doc(a, `users/${OWNER}/tokens/t1`), { token: 'x'.repeat(30), platform: 'android', updated_at: now() });
  });
}
beforeEach(seed);

test('stranger denied device, live, history', async () => {
  const s = db(STRANGER);
  await assertFails(getDoc(doc(s, 'devices/PA-001')));
  await assertFails(getDoc(doc(s, 'devices/PA-001/live/current')));
  await assertFails(getDoc(doc(s, 'devices/PA-001/history/h1')));
});
test('anonymous and unauthenticated denied everything', async () => {
  for (const d of [anon(), noauth()]) {
    await assertFails(getDoc(doc(d, 'devices/PA-001')));
    await assertFails(getDoc(doc(d, 'devices/PA-001/live/current')));
    await assertFails(getDoc(doc(d, `users/${OWNER}`)));
    await assertFails(setDoc(doc(d, 'users/anon1'), { display_name: 'A', created_at: now() }));
  }
  // anonymous even when listed as a member
  await env.withSecurityRulesDisabled(async (c) => {
    await updateDoc(doc(c.firestore(), 'devices/PA-001'), { member_uids: [OWNER, 'anon1'] });
  });
  await assertFails(getDoc(doc(anon(), 'devices/PA-001')));
  await assertFails(getDoc(doc(anon(), 'devices/PA-001/live/current')));
});
test('owner and member can read', async () => {
  for (const u of [OWNER, MEMBER]) {
    await assertSucceeds(getDoc(doc(db(u), 'devices/PA-001')));
    await assertSucceeds(getDoc(doc(db(u), 'devices/PA-001/live/current')));
    await assertSucceeds(getDoc(doc(db(u), 'devices/PA-001/history/h1')));
    await assertSucceeds(getDocs(query(collection(db(u), 'devices'), where('member_uids', 'array-contains', u))));
    await assertSucceeds(getDocs(collection(db(u), 'devices/PA-001/history')));
  }
});
test('nobody can write device, live, history, controls', async () => {
  for (const u of [OWNER, MEMBER, STRANGER]) {
    const d = db(u);
    await assertFails(setDoc(doc(d, 'devices/PA-001'), { name: 'x', member_uids: [u] }));
    await assertFails(updateDoc(doc(d, 'devices/PA-001'), { name: 'hacked' }));
    await assertFails(deleteDoc(doc(d, 'devices/PA-001')));
    await assertFails(setDoc(doc(d, 'devices/NEW-1'), { member_uids: [u] }));
    await assertFails(setDoc(doc(d, 'devices/PA-001/live/current'), { pm25: 1 }));
    await assertFails(setDoc(doc(d, 'devices/PA-001/history/h2'), { pm25: 1 }));
    await assertFails(setDoc(doc(d, 'devices/PA-001/controls/c'), { mode: 'MANUAL' }));
    await assertFails(getDoc(doc(d, 'devices/PA-001/controls/c')));
  }
});
test('user cannot add self to member_uids', async () => {
  await assertFails(updateDoc(doc(db(STRANGER), 'devices/PA-001'), { member_uids: [OWNER, MEMBER, STRANGER] }));
  await assertFails(updateDoc(doc(db(MEMBER), 'devices/PA-001'), { member_uids: [OWNER, MEMBER, STRANGER] }));
});
test('removed member loses access at once', async () => {
  await assertSucceeds(getDoc(doc(db(MEMBER), 'devices/PA-001/live/current')));
  await env.withSecurityRulesDisabled(async (c) => {
    await updateDoc(doc(c.firestore(), 'devices/PA-001'), { member_uids: [OWNER] });
  });
  await assertFails(getDoc(doc(db(MEMBER), 'devices/PA-001')));
  await assertFails(getDoc(doc(db(MEMBER), 'devices/PA-001/live/current')));
  await assertFails(getDoc(doc(db(MEMBER), 'devices/PA-001/history/h1')));
});
test('secrets and share codes unreadable and unwritable', async () => {
  for (const u of [OWNER, MEMBER, STRANGER]) {
    await assertFails(getDoc(doc(db(u), 'device_secrets/PA-001')));
    await assertFails(getDoc(doc(db(u), 'share_codes/ABCD1234')));
    await assertFails(setDoc(doc(db(u), 'share_codes/ZZZZ9999'), { device_id: 'PA-001' }));
    await assertFails(setDoc(doc(db(u), 'device_secrets/PA-001'), { key_hash: 'y' }));
  }
});
test('list without filter or with wrong filter denied', async () => {
  const d = db(OWNER);
  await assertFails(getDocs(collection(d, 'devices')));
  await assertFails(getDocs(query(collection(d, 'devices'), where('owner_uid', '==', OWNER))));
  await assertFails(getDocs(query(collection(db(STRANGER), 'devices'), where('member_uids', 'array-contains', OWNER))));
});
test('stranger own-filter list returns nothing', async () => {
  const r = await assertSucceeds(getDocs(query(collection(db(STRANGER), 'devices'), where('member_uids', 'array-contains', STRANGER))));
  if (r.size !== 0) throw new Error('leak');
});
test('profile: valid write ok; extra, oversize, wrong type rejected', async () => {
  const d = db(STRANGER); const ref = doc(d, `users/${STRANGER}`);
  await assertSucceeds(setDoc(ref, { display_name: 'Sam', created_at: now() }));
  await assertSucceeds(updateDoc(ref, { display_name: 'Sam2' }));
  await assertFails(updateDoc(ref, { display_name: 'x'.repeat(41) }));
  await assertFails(updateDoc(ref, { display_name: '' }));
  await assertFails(updateDoc(ref, { display_name: 5 }));
  await assertFails(updateDoc(ref, { is_admin: true }));
  await assertFails(updateDoc(ref, { created_at: now() }));
  await assertFails(deleteDoc(ref));
  const r2 = doc(db('u2'), 'users/u2');
  await assertFails(setDoc(r2, { display_name: 'A', created_at: now(), extra: 1 }));
  await assertFails(setDoc(r2, { display_name: 'A' }));
  await assertFails(setDoc(r2, { display_name: 'A', created_at: 'now' }));
});
test('another user cannot touch profile, events, tokens, settings', async () => {
  const s = db(STRANGER);
  await assertFails(getDoc(doc(s, `users/${OWNER}`)));
  await assertFails(setDoc(doc(s, `users/${OWNER}`), { display_name: 'x', created_at: now() }));
  await assertFails(getDoc(doc(s, `users/${OWNER}/events/e1`)));
  await assertFails(getDocs(collection(s, `users/${OWNER}/events`)));
  await assertFails(getDoc(doc(s, `users/${OWNER}/settings/alerts`)));
  await assertFails(getDoc(doc(s, `users/${OWNER}/tokens/t1`)));
  await assertFails(setDoc(doc(s, `users/${OWNER}/tokens/t2`), { token: 'y'.repeat(30), platform: 'ios', updated_at: now() }));
});
test('owner reads events/settings, cannot write them', async () => {
  const o = db(OWNER);
  await assertSucceeds(getDoc(doc(o, `users/${OWNER}/events/e1`)));
  await assertSucceeds(getDoc(doc(o, `users/${OWNER}/settings/alerts`)));
  await assertFails(setDoc(doc(o, `users/${OWNER}/events/e2`), { title: 'x' }));
  await assertFails(setDoc(doc(o, `users/${OWNER}/settings/alerts`), { enabled: false }));
});
test('tokens: valid ok; bad platform, short/long token, extra field rejected', async () => {
  const o = db(OWNER);
  const ok = { token: 'z'.repeat(40), platform: 'android', updated_at: now() };
  await assertSucceeds(setDoc(doc(o, `users/${OWNER}/tokens/t9`), ok));
  await assertFails(setDoc(doc(o, `users/${OWNER}/tokens/t9`), { ...ok, platform: 'toaster' }));
  await assertFails(setDoc(doc(o, `users/${OWNER}/tokens/t9`), { ...ok, token: 'short' }));
  await assertFails(setDoc(doc(o, `users/${OWNER}/tokens/t9`), { ...ok, token: 'z'.repeat(4097) }));
  await assertFails(setDoc(doc(o, `users/${OWNER}/tokens/t9`), { ...ok, extra: 1 }));
  await assertFails(setDoc(doc(o, `users/${OWNER}/tokens/${'i'.repeat(201)}`), ok));
});
