/**
 * Encrypts what a customer types on a borrowed phone (their guest PIN and SMS code) to Bilyon's own key, so this phone
 * only ever carries a sealed envelope. The key must come with a signature by the server key we already hold, or we
 * refuse to use it. Server side: backend/apps/guestpay/seal.py.
 */
import {chacha20poly1305} from '@noble/ciphers/chacha';
import {hkdf} from '@noble/hashes/hkdf';
import {sha256} from '@noble/hashes/sha2';
import {b64u, concat, equal, fromB64u, utf8, uuidToBytes} from '../lib/bytes';
import {openExchange} from '../lib/curve';
import {ServerKey, verifyServer} from '../touch/identity';

export function checkSealKey(key: string, cert: string, server: ServerKey): Uint8Array {
  const {payload} = verifyServer(fromB64u(cert), server);
  const raw = fromB64u(key);
  if (payload.typ !== 'bilyon.guest-key' || !(payload.key instanceof Uint8Array)
      || !equal(payload.key, raw)) {
    throw new Error('This connection isn\'t safe for typing a PIN. Pay another way.');
  }
  return raw;
}

export function sealForServer(data: {pin: string; code: string}, serverKey: Uint8Array, paymentId: string,
                              /** Fixed only in tests. */ ephemeral?: Uint8Array): string {
  const mine = openExchange(ephemeral);
  const eph = mine.pub;
  const shared = mine.agree(serverKey);
  const ref = uuidToBytes(paymentId);
  const key = hkdf(sha256, shared, concat(eph, serverKey), concat(utf8('bilyon-guest-v1'), ref), 32);
  // The key is used for this one message, so a zero nonce is safe.
  const sealed = chacha20poly1305(key, new Uint8Array(12), ref).encrypt(utf8(JSON.stringify(data)));
  return b64u(concat(eph, sealed));
}
