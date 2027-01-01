/**
 * COSE_Sign1 / ES256 (RFC 9052), wire-compatible with backend/apps/core/crypto/cose.py.
 *   COSE_Sign1 = 18([protected: bstr .cbor {1: -7, 4: kid}, {}, payload: bstr, signature: r||s])
 */
import {p256} from '@noble/curves/p256';
import {decode, encode, CborValue, Tagged, isTextMap} from './cbor';
import {equal, fromUtf8, hex, sha256, utf8} from './bytes';
import {verify} from './curve';

export const ALG_ES256 = -7;
const TAG_SIGN1 = 18;

export class CoseError extends Error {}

/** Anything that can produce a raw (r||s) ES256 signature over a message: TEE, Secure Enclave, simulator. */
export interface Signer {
  readonly kid: string;
  readonly publicKey: Uint8Array; // 65-byte uncompressed point
  sign(message: Uint8Array, reason: string): Promise<Uint8Array>;
}

export function kidFor(publicKey: Uint8Array): string {
  return hex(sha256(publicKey)).slice(0, 32);
}

function sigStructure(protectedBytes: Uint8Array, payload: Uint8Array): Uint8Array {
  return encode(['Signature1', protectedBytes, new Uint8Array(0), payload]);
}

export async function sign1(payload: {[k: string]: CborValue}, signer: Signer, reason: string): Promise<Uint8Array> {
  const protectedBytes = encode(new Map<CborValue, CborValue>([[1, ALG_ES256], [4, utf8(signer.kid)]]));
  const body = encode(payload);
  const sig = await signer.sign(sigStructure(protectedBytes, body), reason);
  if (sig.length !== 64) {
    throw new CoseError('signer must return a 64-byte raw signature');
  }
  return encode(new Tagged(TAG_SIGN1, [protectedBytes, new Map(), body, sig]));
}

export interface ParsedSign1 {
  kid: string;
  payload: {[k: string]: CborValue};
  protectedBytes: Uint8Array;
  payloadBytes: Uint8Array;
  signature: Uint8Array;
}

export function parseSign1(data: Uint8Array): ParsedSign1 {
  let obj: CborValue;
  try {
    obj = decode(data);
  } catch (e) {
    throw new CoseError(`malformed CBOR: ${(e as Error).message}`);
  }
  if (obj instanceof Tagged) {
    if (obj.tag !== TAG_SIGN1) {
      throw new CoseError('not a COSE_Sign1');
    }
    obj = obj.value;
  }
  if (!Array.isArray(obj) || obj.length !== 4) {
    throw new CoseError('COSE_Sign1 must be a 4-element array');
  }
  const [p, , payloadBytes, signature] = obj;
  if (!(p instanceof Uint8Array) || !(payloadBytes instanceof Uint8Array) || !(signature instanceof Uint8Array)) {
    throw new CoseError('COSE_Sign1 field types');
  }
  const header = decode(p);
  if (!(header instanceof Map) || header.get(1) !== ALG_ES256) {
    throw new CoseError('unsupported COSE algorithm');
  }
  const kidBytes = header.get(4);
  const payload = decode(payloadBytes);
  if (!isTextMap(payload)) {
    throw new CoseError('payload must be a text-keyed map');
  }
  return {
    kid: kidBytes instanceof Uint8Array ? fromUtf8(kidBytes) : '',
    payload,
    protectedBytes: p,
    payloadBytes,
    signature,
  };
}

export function verify1(data: Uint8Array, publicKey: Uint8Array): ParsedSign1 {
  const parsed = parseSign1(data);
  if (parsed.signature.length !== 64) {
    throw new CoseError('bad signature length');
  }
  if (!verify(publicKey, sigStructure(parsed.protectedBytes, parsed.payloadBytes), parsed.signature)) {
    throw new CoseError('bad signature');
  }
  return parsed;
}

export function derToRaw(der: Uint8Array): Uint8Array {
  return p256.Signature.fromDER(der).toCompactRawBytes();
}

export function rawToDer(raw: Uint8Array): Uint8Array {
  return p256.Signature.fromCompact(raw).toDERRawBytes();
}

/** Software signer used by the TEE simulator and tests (never for production keys). */
export class SoftwareSigner implements Signer {
  readonly publicKey: Uint8Array;
  readonly kid: string;
  constructor(private readonly privateKey: Uint8Array = p256.utils.randomPrivateKey()) {
    this.publicKey = p256.getPublicKey(privateKey, false);
    this.kid = kidFor(this.publicKey);
  }
  async sign(message: Uint8Array): Promise<Uint8Array> {
    return p256.sign(sha256(message), this.privateKey).toCompactRawBytes();
  }
  exportPrivate(): Uint8Array {
    return this.privateKey.slice();
  }
}

export function samePoint(a: Uint8Array, b: Uint8Array): boolean {
  return equal(a, b);
}
