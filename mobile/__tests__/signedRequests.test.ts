/** The app's half of "every request is signed by this phone", checked against text produced by the server's code. */
import {p256} from '@noble/curves/p256';
import {ApiError, BilyonApi} from '../src/api/client';
import {bioAlias, DeviceAuth} from '../src/auth/deviceAuth';
import {checkSealKey, sealForServer} from '../src/guest/seal';
import {b64u, fromB64u, sha256, utf8} from '../src/lib/bytes';
import {sign1, SoftwareSigner} from '../src/lib/cose';
import type {DeviceSignals} from '../src/native/types';
import {TeeSimulator} from '../src/simulator/TeeSimulator';
import vectors from './fixtures/cose_vectors.json';

const SIGNALS: DeviceSignals = {rooted: false, emulator: true, debugger: false, hooked: false, screen_lock: true,
  biometrics: 'fingerprint'};
const PHONE = '+251911000101';
const ok = (key: Uint8Array, text: string, sig: string): boolean => p256.verify(fromB64u(sig), sha256(utf8(text)), key);

function header(h: string): {kind: string; t: string; n: string; s: string} {
  const [kind = '', ...rest] = h.split(';');
  return {kind, t: '', n: '', s: '', ...Object.fromEntries(rest.map(x => x.split('=', 2) as [string, string]))};
}

describe('signed requests', () => {
  const v = vectors.requests;

  it('signs exactly the text the server rebuilds, with a new nonce each time', async () => {
    const auth = new DeviceAuth(new TeeSimulator('x'), PHONE);
    const key = (await auth.signer()).publicKey;
    const a = header(await auth.proof(v.method, v.path, v.body, v.token));
    const b = header(await auth.proof(v.method, v.path, v.body, v.token));
    expect(a.kind).toBe('v1');
    expect(a.n).toMatch(/^[A-Za-z0-9_-]{16,64}$/);
    expect(a.n).not.toBe(b.n);
    expect(ok(key, v.write.replace('<time>', a.t).replace('<nonce>', a.n), a.s)).toBe(true);
    const before = header(await auth.proof('POST', '/v1/auth/pin/login', '', null));
    expect(ok(key, v.write_before_sign_in.replace('<time>', before.t).replace('<nonce>', before.n), before.s)).toBe(true);
    // One changed byte in the body and the signature no longer fits.
    const other = header(await auth.proof(v.method, v.path, v.body.replace('12000', '92000'), v.token));
    expect(ok(key, v.write.replace('<time>', other.t).replace('<nonce>', other.n), other.s)).toBe(false);
  });

  it('shares one signature between reads for two minutes, then makes a new one', async () => {
    let now = 1_900_000_000_000;
    const auth = new DeviceAuth(new TeeSimulator('x'), PHONE, () => now);
    const key = (await auth.signer()).publicKey;
    const first = await auth.proof('GET', '/v1/me', '', v.token);
    now += 60_000;
    expect(await auth.proof('GET', '/v1/transactions', '', v.token)).toBe(first);
    const h = header(first);
    expect(h.kind).toBe('r1');
    expect(ok(key, v.read.replace('<time>', h.t), h.s)).toBe(true);
    now += 61_000;
    expect(await auth.proof('GET', '/v1/me', '', v.token)).not.toBe(first);
    expect(await auth.proof('GET', '/v1/me', '', 'another-token')).not.toBe(first);
  });

  it('proves it holds the key when it joins an account', async () => {
    const auth = new DeviceAuth(new TeeSimulator('x'), PHONE);
    const f = await auth.enrolFields('ticket-1', {deviceId: 'android-1', name: 'Pixel', platform: 'android', signals: SIGNALS});
    expect(ok(fromB64u(f.device_key), v.enrol.replace('KEY', f.device_key), f.device_proof)).toBe(true);
    expect(f.key_level).toBe('software');
    expect(f.signals).toEqual({rooted: false, emulator: true, debugger: false, hooked: false, screen_lock: true});
  });

  it('keeps one key per account, and a separate fingerprint key', async () => {
    const tee = new TeeSimulator('x');
    const mine = (await new DeviceAuth(tee, PHONE).signer()).kid;
    expect((await new DeviceAuth(tee, PHONE).signer()).kid).toBe(mine);
    expect((await new DeviceAuth(tee, '+251911000102').signer()).kid).not.toBe(mine);
    expect((await tee.getOrCreateSigner(bioAlias(PHONE))).kid).not.toBe(mine);
    await new DeviceAuth(tee, PHONE).proof('POST', '/x', '', null);
    expect(tee.prompts).toEqual([]); // signing requests never bothers anyone
    await new DeviceAuth(tee, PHONE).bioConfirm('hash', 'Pay Liya');
    expect(tee.prompts).toEqual(['Pay Liya']);
  });

  it('signs again for every retry, and corrects a wrong clock once', async () => {
    const seen: ReturnType<typeof header>[] = [];
    const serverNow = Math.floor(Date.now() / 1000) + 7200; // the phone is two hours behind
    let tries = 0;
    const api = new BilyonApi('https://pay.test', async (_url, init) => {
      const h = header(init.headers['Bilyon-Proof'] ?? '');
      seen.push(h);
      tries += 1;
      if (tries === 1) {
        throw new TypeError('network');
      }
      const late = Math.abs(Number(h.t) - serverNow) > 300;
      const body = late ? {error: {code: 'PROOF_CLOCK', message: 'clock', detail: {server_time: serverNow}}} : {ok: true};
      return {status: late ? 401 : 200, json: async () => body, text: async () => ''};
    }, async () => undefined);
    api.signer = new DeviceAuth(new TeeSimulator('x'), PHONE);
    await expect(api.request('POST', '/v1/x', {a: 1}, {idempotencyKey: 'key-12345'})).resolves.toEqual({ok: true});
    expect(new Set(seen.map(h => h.n)).size).toBe(3);
    expect(Math.abs(Number(seen[2]!.t) - serverNow)).toBeLessThan(5);

    const broken = new BilyonApi('https://pay.test', async () => ({status: 401, json: async () => ({error: {code: 'PROOF_CLOCK',
      message: 'clock', detail: {server_time: serverNow}}}), text: async () => ''}), async () => undefined);
    broken.signer = new DeviceAuth(new TeeSimulator('x'), PHONE);
    await expect(broken.request('GET', '/v1/me')).rejects.toBeInstanceOf(ApiError); // no endless loop
  });
});

describe('what is typed on a borrowed phone', () => {
  it('is sealed exactly the way the server opens it', () => {
    const g = vectors.guest;
    const eph = Uint8Array.from((g.ephemeral.match(/../g) ?? []).map(x => parseInt(x, 16)));
    expect(sealForServer({pin: g.pin, code: g.code}, fromB64u(g.server_key), g.payment_id, eph)).toBe(g.sealed);
    const a = sealForServer({pin: g.pin, code: g.code}, fromB64u(g.server_key), g.payment_id);
    expect(a).not.toBe(sealForServer({pin: g.pin, code: g.code}, fromB64u(g.server_key), g.payment_id));
  });

  it('refuses a key that Bilyon did not sign', async () => {
    const server = new SoftwareSigner();
    const key = fromB64u(vectors.guest.server_key);
    const cert = b64u(await sign1({v: 1, typ: 'bilyon.guest-key', key}, server, ''));
    const pinned = {kid: server.kid, publicKey: server.publicKey};
    expect(checkSealKey(b64u(key), cert, pinned)).toEqual(key);
    const theirs = p256.getPublicKey(p256.utils.randomPrivateKey(), false);
    expect(() => checkSealKey(b64u(theirs), cert, pinned)).toThrow('isn\'t safe');
    const proxy = new SoftwareSigner();
    const fake = await sign1({v: 1, typ: 'bilyon.guest-key', key: theirs}, proxy, '');
    expect(() => checkSealKey(b64u(theirs), b64u(fake), pinned)).toThrow();
  });
});
