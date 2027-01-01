import {b64u, fromB64u, uuidToBytes, uuidv4} from '../src/lib/bytes';
import {parseSign1, sign1, SoftwareSigner} from '../src/lib/cose';
import {UserVerificationError} from '../src/lib/webauthn';
import {SyncQueue, SyncResult} from '../src/offline/syncQueue';
import {MemoryStore, OfflineBundle} from '../src/offline/types';
import {OfflineVault} from '../src/offline/vault';
import {OfflineVerifier} from '../src/offline/verifier';
import {TeeSimulator} from '../src/simulator/TeeSimulator';

const NOW = 1_900_000_000;
const payer = uuidv4();
const payee = uuidv4();

async function makeAllowance(server: SoftwareSigner, devicePub: Uint8Array, cap = 10_000, ccy = 'USD',
                             id = uuidv4()): Promise<string> {
  const {kidFor} = require('../src/lib/cose');
  return b64u(await sign1({v: 1, typ: 'bilyon.allowance', aid: uuidToBytes(id), uid: uuidToBytes(payer),
    kid: kidFor(devicePub), dpk: devicePub, ccy, cap, iat: NOW, exp: NOW + 72 * 3600}, server, 'x'));
}

async function setup(cap = 10_000) {
  const server = new SoftwareSigner();
  const tee = new TeeSimulator('http://localhost:8081');
  const signer = await tee.getOrCreateSigner('offline');
  const store = new MemoryStore();
  const vault = new OfflineVault(store, signer, () => NOW + 60);
  await vault.addAllowance(await makeAllowance(server, signer.publicKey, cap));
  const verifier = new OfflineVerifier(new MemoryStore(), {kid: server.kid, publicKey: server.publicKey}, [payee],
    () => NOW + 120);
  return {server, tee, signer, store, vault, verifier};
}

describe('OfflineVault (payer)', () => {
  it('mints sequential, verifiable tokens and tracks the offline balance', async () => {
    const {vault, verifier} = await setup();
    const b1 = await vault.mint(payee, 1_500, 'USD');
    const b2 = await vault.mint(payee, 2_000, 'USD');
    expect(vault.available('USD')).toBe(6_500);
    const r1 = await verifier.accept(b1);
    const r2 = await verifier.accept(b2);
    expect(r1).toMatchObject({ok: true, amount: 1_500, seq: 1, payerId: payer});
    expect(r2).toMatchObject({ok: true, seq: 2});
    expect(await verifier.accept(b1)).toEqual({ok: false, reason: 'ALREADY_RECEIVED'});
  });

  it('refuses to overspend and requires a matching device key', async () => {
    const {vault, server} = await setup(1_000);
    await expect(vault.mint(payee, 1_001, 'USD')).rejects.toMatchObject({code: 'INSUFFICIENT_OFFLINE_FUNDS'});
    await expect(vault.mint(payee, 10, 'EUR')).rejects.toMatchObject({code: 'INSUFFICIENT_OFFLINE_FUNDS'});
    const foreign = await makeAllowance(server, new SoftwareSigner().publicKey);
    await expect(vault.addAllowance(foreign)).rejects.toMatchObject({code: 'WRONG_DEVICE'});
  });

  it('write-ahead: a failed biometric burns the seq but restores the balance; seq survives restart', async () => {
    const {vault, tee, store, signer} = await setup();
    tee.biometricMatch = false;
    await expect(vault.mint(payee, 500, 'USD')).rejects.toBeInstanceOf(UserVerificationError);
    expect(vault.available('USD')).toBe(10_000);
    tee.biometricMatch = true;
    const b = await vault.mint(payee, 500, 'USD');
    expect(parseSign1(fromB64u(b.token)).payload.seq).toBe(2);
    const reopened = new OfflineVault(store, signer, () => NOW + 60);
    await reopened.load();
    const b2 = await reopened.mint(payee, 1, 'USD');
    expect(parseSign1(fromB64u(b2.token)).payload.seq).toBe(3);
  });

  it('concurrent taps never reuse a sequence number', async () => {
    const {vault} = await setup();
    const bundles = await Promise.all(Array.from({length: 8}, () => vault.mint(payee, 100, 'USD')));
    const seqs = bundles.map(b => parseSign1(fromB64u(b.token)).payload.seq);
    expect(new Set(seqs).size).toBe(8);
  });
});

describe('OfflineVerifier (payee)', () => {
  it('detects a same-seq double-spend and cap overrun locally', async () => {
    const {verifier, signer, server, vault} = await setup(3_000);
    const allowance = vault.list()[0]!.cose;
    const aid = vault.list()[0]!.id;
    const mk = async (seq: number, amt: number) => ({allowance, token: b64u(await sign1({
      v: 1, typ: 'bilyon.offline-pay', aid: uuidToBytes(aid), seq, nonce: new Uint8Array(16).fill(seq + amt),
      payee: uuidToBytes(payee), amt, ccy: 'USD', iat: NOW + 10, exp: NOW + 3600}, signer, 'x'))});
    expect((await verifier.accept(await mk(1, 1_000))).ok).toBe(true);
    expect(await verifier.accept(await mk(1, 999))).toEqual({ok: false, reason: 'DOUBLE_SPEND'});
    expect(await verifier.accept(await mk(2, 2_500))).toEqual({ok: false, reason: 'CAP_EXCEEDED'});
    // A forged allowance (not signed by the server) is rejected.
    const forged = await makeAllowance(new SoftwareSigner(), signer.publicKey, 10 ** 9, 'USD', aid);
    expect(verifier.check({allowance: forged, token: (await mk(3, 1)).token})).toEqual(
      {ok: false, reason: 'BAD_ALLOWANCE_SIGNATURE'});
    expect(server.kid).toHaveLength(32);
  });

  it('rejects expired tokens', async () => {
    const {vault, server} = await setup();
    const b = await vault.mint(payee, 100, 'USD', {ttlSeconds: 60});
    const late = new OfflineVerifier(new MemoryStore(), {kid: server.kid, publicKey: server.publicKey}, [payee],
      () => NOW + 3600);
    expect(late.check(b)).toEqual({ok: false, reason: 'TOKEN_EXPIRED'});
  });
});

describe('SyncQueue', () => {
  const bundle = (n: number): OfflineBundle => ({allowance: 'AA', token: b64u(Uint8Array.of(n, n, n))});

  it('settles, dead-letters rejections, dedupes and backs off on network failure', async () => {
    let online = false;
    let now = 0;
    const calls: number[] = [];
    const transport = async (bs: OfflineBundle[]): Promise<SyncResult[]> => {
      calls.push(bs.length);
      if (!online) {
        throw new Error('offline');
      }
      return bs.map((b, i) => ({token_hash: SyncQueue.hashOf(b),
        status: i === 1 ? 'REJECTED' : i === 2 ? 'DUPLICATE' : 'SETTLED', reason: i === 1 ? 'DOUBLE_SPEND' : undefined}));
    };
    const store = new MemoryStore();
    const q = new SyncQueue(store, transport, () => now);
    for (const n of [1, 2, 3]) {
      await q.enqueue(bundle(n), 'payee');
    }
    await q.enqueue(bundle(1), 'payee');
    expect(q.size).toBe(3);
    await q.flush();
    expect(q.size).toBe(3);
    expect(q.nextAttemptAt).toBeGreaterThan(0);
    online = true;
    await q.flush(); // still backing off
    expect(calls).toHaveLength(1);
    now = q.nextAttemptAt;
    await q.flush();
    expect(q.size).toBe(0);
    expect(q.deadLetters.map(d => d.reason)).toEqual(['DOUBLE_SPEND']);
    expect(q.settledCount).toBe(2);
    // Durable across restarts.
    const q2 = new SyncQueue(store, transport, () => now);
    await q2.load();
    expect(q2.deadLetters).toHaveLength(1);
    await q2.enqueue(bundle(1), 'payee'); // already settled -> ignored
    expect(q2.size).toBe(0);
  });
});
