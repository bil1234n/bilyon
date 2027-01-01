/**
 * P-256 where speed matters. Checking one signature keeps the JavaScript engine of a cheap phone busy for a few hundred
 * milliseconds, and a touch needs three on each side; the phone's own crypto library does it in under one. Browsers,
 * tests and the simulator use noble.
 */
import {p256} from '@noble/curves/p256';
import {b64u, fromB64u, sha256} from './bytes';

/** NativeModules.BilyonCurve. These calls are synchronous: they take microseconds. */
export interface CurveNativeModule {
  /** `signature`: r||s. */
  verify(publicKey: string, message: string, signature: string): boolean;
  /** Makes a throwaway key pair that stays on the native side. "id.publicKey" */
  openExchange(): string;
  /** The shared secret, once; null when their key isn't a point on the curve. */
  agree(id: string, theirs: string): string | null;
  random(n: number): number[];
}

let native: CurveNativeModule | null = null;

/** Called once at start-up, on phones that have the native module. */
export function setNativeCurve(m: CurveNativeModule | null): void {
  native = m;
}

/** ECDSA with SHA-256. High-s signatures are fine: Android's Keystore and OpenSSL make them. */
export function verify(publicKey: Uint8Array, message: Uint8Array, signature: Uint8Array): boolean {
  if (signature.length !== 64 || publicKey.length !== 65) {
    return false;
  }
  try {
    return native ? native.verify(b64u(publicKey), b64u(message), b64u(signature))
      : p256.verify(signature, sha256(message), publicKey, {lowS: false});
  } catch {
    return false;
  }
}

/** One side of a key agreement, used once. */
export interface Exchange {
  readonly pub: Uint8Array; // 65 bytes, uncompressed
  /** The shared secret (x coordinate). Throws if their key is not a valid point. The private half is gone afterwards. */
  agree(theirs: Uint8Array): Uint8Array;
}

/** `priv` fixes the key, for tests. */
export function openExchange(priv?: Uint8Array): Exchange {
  if (native && !priv) {
    const [id = '', pub = ''] = native.openExchange().split('.');
    const mod = native;
    return {pub: fromB64u(pub), agree: theirs => {
      const secret = theirs.length === 65 ? mod.agree(id, b64u(theirs)) : null;
      if (!secret) {
        throw new Error('Not a valid key');
      }
      return fromB64u(secret);
    }};
  }
  let mine: Uint8Array | null = priv ?? p256.utils.randomPrivateKey();
  return {pub: p256.getPublicKey(mine, false), agree: theirs => {
    if (!mine || theirs.length !== 65) {
      throw new Error('Not a valid key');
    }
    const secret = p256.getSharedSecret(mine, theirs, true).slice(1);
    mine = null;
    return secret;
  }};
}
