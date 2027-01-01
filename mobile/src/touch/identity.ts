/**
 * Who is on the other phone? While online, every phone fetches a card signed by Bilyon: its owner's name (checked
 * against an ID when `verified`), the wallet or shop it may be paid as, and the phone's own public key. Offline, the
 * other phone checks our signature on the card, and the phone proves it holds that key. A made-up name can't pass.
 */
import {bytesToUuid} from '../lib/bytes';
import {CoseError, kidFor, ParsedSign1, parseSign1, verify1} from '../lib/cose';

export const IDENTITY_TYP = 'bilyon.identity';
export const BLOCKLIST_TYP = 'bilyon.blocked';
const SKEW_S = 300;

export interface ServerKey {
  kid: string;
  publicKey: Uint8Array;
  /** While Bilyon changes its key, the next or the previous one counts as well. */
  others?: readonly {kid: string; publicKey: Uint8Array}[];
}

/** Opens something Bilyon signed, or throws. */
export function verifyServer(cose: Uint8Array, server: ServerKey): ParsedSign1 {
  const {kid} = parseSign1(cose);
  const key = [server, ...(server.others ?? [])].find(k => k.kid === kid);
  if (!key) {
    throw new CoseError('Not signed by Bilyon');
  }
  return verify1(cose, key.publicKey);
}

export interface Identity {
  id: string;
  kind: 'person' | 'business';
  name: string;
  handle: string;
  verified: boolean;
  deviceKey: Uint8Array;
  expiresAt: number;
}

export class TouchError extends Error {
  constructor(public readonly code: string, message: string) {
    super(message);
  }
}

/** Phones Bilyon has blocked (lost, frozen, or caught double-spending), as a signed list of 8-byte key prefixes. */
export class Blocklist {
  private constructor(private readonly ids: ReadonlySet<string>, readonly issuedAt: number) {}

  static empty(): Blocklist {
    return new Blocklist(new Set(), 0);
  }

  static parse(cose: Uint8Array, server: ServerKey): Blocklist {
    const {payload} = verifyServer(cose, server);
    const packed = payload.ids;
    if (payload.typ !== BLOCKLIST_TYP || !(packed instanceof Uint8Array)
        || packed.length % 8 !== 0) {
      throw new TouchError('BAD_BLOCKLIST', 'Not a block list');
    }
    const ids = new Set<string>();
    for (let i = 0; i < packed.length; i += 8) {
      ids.add(Array.from(packed.subarray(i, i + 8), x => x.toString(16).padStart(2, '0')).join(''));
    }
    return new Blocklist(ids, Number(payload.iat));
  }

  /** `kid` is the hex key id (kidFor). */
  has(kid: string): boolean {
    return this.ids.has(kid.slice(0, 16));
  }

  get size(): number {
    return this.ids.size;
  }
}

export function verifyCard(card: Uint8Array, server: ServerKey, blocked: Blocklist, now: number): Identity {
  let p;
  try {
    p = verifyServer(card, server);
  } catch {
    throw new TouchError('BAD_CARD', 'This phone\'s Bilyon card is not genuine');
  }
  const c = p.payload;
  const key = c.dpk;
  if (c.typ !== IDENTITY_TYP || c.v !== 1 || !(key instanceof Uint8Array) || key.length !== 65
      || !(c.pid instanceof Uint8Array) || c.pid.length !== 16 || (c.knd !== 'person' && c.knd !== 'business')
      || typeof c.nam !== 'string' || typeof c.hdl !== 'string') {
    throw new TouchError('BAD_CARD', 'This phone\'s Bilyon card is not genuine');
  }
  if (Number(c.exp) < now - SKEW_S) {
    throw new TouchError('CARD_EXPIRED', 'Their phone has been offline too long. Ask them to open Bilyon with internet.');
  }
  if (blocked.has(kidFor(key))) {
    throw new TouchError('BLOCKED', 'Bilyon has blocked this phone. Don\'t pay it.');
  }
  return {id: bytesToUuid(c.pid), kind: c.knd, name: c.nam, handle: c.hdl, verified: c.ver === true, deviceKey: key,
    expiresAt: Number(c.exp)};
}
