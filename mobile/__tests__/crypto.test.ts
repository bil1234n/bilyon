import {b64u, bytesToUuid, hex as toHex, fromB64u, fromUtf8, utf8, uuidToBytes, uuidv4} from '../src/lib/bytes';
import {decode, decodePrefix, encode, Tagged} from '../src/lib/cbor';
import {CoseError, derToRaw, parseSign1, rawToDer, sign1, SoftwareSigner, verify1} from '../src/lib/cose';
import {OfflineVerifier} from '../src/offline/verifier';
import {MemoryStore} from '../src/offline/types';

const vectors = require('./fixtures/cose_vectors.json');

describe('base64url / utf8 / uuid', () => {
  it('round-trips all lengths', () => {
    for (let n = 0; n < 70; n++) {
      const b = Uint8Array.from({length: n}, (_, i) => (i * 37 + n) & 0xff);
      expect(fromB64u(b64u(b))).toEqual(b);
    }
    expect(b64u(utf8('hello'))).toBe('aGVsbG8');
    expect(() => fromB64u('ab$')).toThrow();
  });

  it('encodes multi-byte UTF-8 without TextEncoder', () => {
    const s = 'Birr ብር €5 😀';
    expect(fromUtf8(utf8(s))).toBe(s);
    expect(Array.from(utf8('€'))).toEqual([0xe2, 0x82, 0xac]);
  });

  it('uuid bytes round-trip and v4 format', () => {
    const u = uuidv4();
    expect(u).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    expect(bytesToUuid(uuidToBytes(u))).toBe(u);
  });
});

describe('CBOR', () => {
  it('matches RFC 8949 Appendix A vectors', () => {
    const hex = (v: Parameters<typeof encode>[0]) => toHex(encode(v));
    expect(hex(0)).toBe('00');
    expect(hex(23)).toBe('17');
    expect(hex(24)).toBe('1818');
    expect(hex(1000)).toBe('1903e8');
    expect(hex(1000000)).toBe('1a000f4240');
    expect(hex(1000000000000)).toBe('1b000000e8d4a51000');
    expect(hex(-1)).toBe('20');
    expect(hex(-1000)).toBe('3903e7');
    expect(hex('IETF')).toBe('6449455446');
    expect(hex([1, [2, 3], [4, 5]])).toBe('8301820203820405');
    expect(hex({a: 1, b: [2, 3]})).toBe('a26161016162820203');
    expect(hex(new Tagged(1, 1363896240))).toBe('c11a514b67b0');
    expect(hex(true)).toBe('f5');
    expect(hex(null)).toBe('f6');
  });

  it('decodes maps with integer keys as Map and rejects trailing bytes / floats', () => {
    const m = decode(encode(new Map<number, number>([[1, -7]])));
    expect(m instanceof Map && m.get(1)).toBe(-7);
    expect(() => decode(Uint8Array.of(0x00, 0x00))).toThrow('trailing');
    expect(() => encode(1.5)).toThrow();
    const {value, length} = decodePrefix(Uint8Array.of(0x01, 0xff));
    expect([value, length]).toEqual([1, 1]);
  });
});

describe('COSE_Sign1 ES256', () => {
  it('signs and verifies; detects tampering', async () => {
    const s = new SoftwareSigner();
    const msg = await sign1({typ: 'x', amt: 5}, s, 'test');
    expect(verify1(msg, s.publicKey).payload.amt).toBe(5);
    const tampered = msg.slice();
    tampered[tampered.length - 70] ^= 1;
    expect(() => verify1(tampered, s.publicKey)).toThrow(CoseError);
    expect(() => verify1(msg, new SoftwareSigner().publicKey)).toThrow('bad signature');
    expect(parseSign1(msg).kid).toBe(s.kid);
  });

  it('converts DER <-> raw', async () => {
    const s = new SoftwareSigner();
    const raw = await s.sign(utf8('m'));
    expect(derToRaw(rawToDer(raw))).toEqual(raw);
  });

  it('verifies allowances and tokens produced by the Python backend', () => {
    const v = new OfflineVerifier(new MemoryStore(), {kid: vectors.server_kid,
      publicKey: fromB64u(vectors.server_public_key)}, [vectors.payee_id], () => vectors.now);
    const r = v.check({allowance: vectors.allowance, token: vectors.token});
    expect(r).toMatchObject({ok: true, amount: 1234, currency: 'USD', payerId: vectors.payer_id,
      allowanceId: vectors.allowance_id, seq: 1});
    const other = new OfflineVerifier(new MemoryStore(), {kid: vectors.server_kid,
      publicKey: fromB64u(vectors.server_public_key)}, [uuidv4()], () => vectors.now);
    expect(other.check({allowance: vectors.allowance, token: vectors.token})).toEqual({ok: false, reason: 'NOT_FOR_ME'});
  });
});
