/** The phone's native crypto and the JavaScript one must be interchangeable: one side of a touch may use either. */
import {createECDH, createPublicKey, createSign, createVerify, generateKeyPairSync, KeyObject, randomBytes} from 'node:crypto';
import {b64u, fromB64u, sha256, utf8} from '../src/lib/bytes';
import {CurveNativeModule, openExchange, setNativeCurve, verify} from '../src/lib/curve';
import {SoftwareSigner} from '../src/lib/cose';

const SPKI = Buffer.from('3059301306072a8648ce3d020106082a8648ce3d030107034200', 'hex');
const toKey = (raw: Uint8Array): KeyObject => createPublicKey({key: Buffer.concat([SPKI, raw]), format: 'der', type: 'spki'});

/** What CurveModule.kt and BilyonCurve.swift do, with OpenSSL standing in for the phone's library. */
function nativeLike(): CurveNativeModule & {calls: string[]} {
  const open = new Map<string, ReturnType<typeof createECDH>>();
  const calls: string[] = [];
  return {
    calls,
    verify: (k, m, s) => {
      calls.push('verify');
      return createVerify('SHA256').update(fromB64u(m)).verify({key: toKey(fromB64u(k)), dsaEncoding: 'ieee-p1363'}, fromB64u(s));
    },
    openExchange: () => {
      const e = createECDH('prime256v1');
      e.generateKeys();
      const id = String(open.size + 1);
      open.set(id, e);
      return `${id}.${b64u(e.getPublicKey())}`;
    },
    agree: (id, theirs) => {
      try {
        const e = open.get(id)!;
        open.delete(id);
        return b64u(e.computeSecret(fromB64u(theirs)));
      } catch {
        return null;
      }
    },
    random: n => [...randomBytes(n)],
  };
}

afterEach(() => setNativeCurve(null));

describe('native and JavaScript curve maths', () => {
  it('agree on every signature, including the high-s ones Android and OpenSSL make', async () => {
    const js = new SoftwareSigner();
    const {publicKey, privateKey} = generateKeyPairSync('ec', {namedCurve: 'prime256v1'});
    const raw = new Uint8Array(publicKey.export({format: 'der', type: 'spki'}).subarray(-65));
    for (let i = 0; i < 12; i++) {
      const m = utf8(`payment ${i}`);
      const mine = await js.sign(m);
      const theirs = new Uint8Array(createSign('SHA256').update(m).sign({key: privateKey, dsaEncoding: 'ieee-p1363'}));
      const bad = theirs.slice();
      bad[10] = bad[10]! ^ 1;
      for (const n of [null, nativeLike()]) {
        setNativeCurve(n);
        expect([verify(js.publicKey, m, mine), verify(raw, m, theirs), verify(raw, m, bad), verify(raw, sha256(m), theirs),
          verify(js.publicKey, m, theirs), verify(raw.slice(0, 64), m, theirs), verify(raw, m, theirs.slice(1))])
          .toEqual([true, true, false, false, false, false, false]);
      }
    }
  });

  it('reach the same secret from either side, refuse points off the curve, and work once', () => {
    const n = nativeLike();
    setNativeCurve(n);
    const phone = openExchange();
    setNativeCurve(null);
    const browser = openExchange();
    const a = browser.agree(phone.pub);
    expect(a).toHaveLength(32);
    expect(phone.agree(browser.pub)).toEqual(a);
    expect(() => browser.agree(phone.pub)).toThrow(); // the private half is gone

    const off = openExchange().pub.slice();
    off[40] = off[40]! ^ 1;
    expect(() => openExchange().agree(off)).toThrow();
    setNativeCurve(nativeLike());
    expect(() => openExchange().agree(off)).toThrow();
    expect(() => openExchange().agree(new Uint8Array(65))).toThrow();
  });

  it('starts on an engine without crypto.getRandomValues, as on a real phone', () => {
    const saved = Object.getOwnPropertyDescriptor(globalThis, 'crypto')!;
    Object.defineProperty(globalThis, 'crypto', {value: undefined, configurable: true, writable: true});
    try {
      jest.isolateModules(() => {
        jest.doMock('react-native', () => ({NativeModules: {BilyonCurve: nativeLike()}}));
        require('../src/lib/secureRandom');
        const {uuidv4} = require('../src/lib/bytes') as typeof import('../src/lib/bytes');
        const ids = new Set(Array.from({length: 50}, () => uuidv4()));
        expect(ids.size).toBe(50);
        expect([...ids][0]).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
      });
    } finally {
      Object.defineProperty(globalThis, 'crypto', saved);
      jest.dontMock('react-native');
    }
  });
});
