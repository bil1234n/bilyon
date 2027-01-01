/**
 * The private channel between two touching phones.
 *
 * Each side makes a throwaway P-256 key for this one touch (P-256 because every phone has it in native code). The shared secret, mixed with everything said so far,
 * gives two message keys (one per direction, ChaCha20-Poly1305) and a few bytes for the woven pattern both screens
 * show. The throwaway keys are dropped afterwards, so a recording of the radio traffic can't be opened later, even
 * with a stolen phone. Somebody in the middle would need two different sessions, and with them two different patterns
 * and a signature they can't make (see protocol.ts).
 */
import {chacha20poly1305} from '@noble/ciphers/chacha';
import {hkdf} from '@noble/hashes/hkdf';
import {sha256 as nobleSha256} from '@noble/hashes/sha2';
import {concat, sha256, utf8} from '../lib/bytes';
import type {Exchange} from '../lib/curve';
import {TouchError} from './identity';

/** Everything both phones have seen, in one hash. Lengths are included so parts can't be shifted into each other. */
export function transcript(...parts: Uint8Array[]): Uint8Array {
  const framed = [utf8('bilyon-touch-v1')];
  for (const p of parts) {
    framed.push(Uint8Array.of((p.length >> 8) & 0xff, p.length & 0xff), p);
  }
  return sha256(concat(...framed));
}

export type Role = 'payer' | 'payee';

export class SecureChannel {
  /** Feeds the pattern both phones display. */
  readonly pattern: Uint8Array;
  /** Names this touch; goes into the payment token. */
  readonly sessionId: Uint8Array;
  private readonly tx: Uint8Array;
  private readonly rx: Uint8Array;
  private sent = 0;
  private received = 0;

  constructor(role: Role, mine: Exchange, theirs: Uint8Array, readonly hash: Uint8Array) {
    let secret: Uint8Array;
    try {
      secret = mine.agree(theirs); // throws when their key isn't a point on the curve
    } catch {
      throw new TouchError('BAD_KEY', 'The other phone sent a bad key');
    }
    const okm = hkdf(nobleSha256, secret, hash, utf8('bilyon touch v1 keys'), 32 + 32 + 8 + 16);
    const toPayer = okm.slice(0, 32);
    const toPayee = okm.slice(32, 64);
    this.tx = role === 'payer' ? toPayee : toPayer;
    this.rx = role === 'payer' ? toPayer : toPayee;
    this.pattern = okm.slice(64, 72);
    this.sessionId = okm.slice(72, 88);
    secret.fill(0);
  }

  private static nonce(n: number): Uint8Array {
    const out = new Uint8Array(12);
    new DataView(out.buffer).setUint32(8, n);
    return out;
  }

  seal(plain: Uint8Array): Uint8Array {
    return chacha20poly1305(this.tx, SecureChannel.nonce(this.sent++), this.hash).encrypt(plain);
  }

  open(sealed: Uint8Array): Uint8Array {
    try {
      return chacha20poly1305(this.rx, SecureChannel.nonce(this.received++), this.hash).decrypt(sealed);
    } catch {
      throw new TouchError('TAMPERED', 'The connection was disturbed. Hold the phones together again.');
    }
  }
}
