import {sha256 as nobleSha256} from '@noble/hashes/sha256';
import {randomBytes as nobleRandom} from '@noble/hashes/utils';

const B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_';
const B64_LOOKUP: Record<string, number> = {};
for (let i = 0; i < B64.length; i++) {
  B64_LOOKUP[B64[i] as string] = i;
}
B64_LOOKUP['+'] = 62;
B64_LOOKUP['/'] = 63;

/** RFC 4648 §5 base64url without padding (no reliance on atob/Buffer, which RN lacks or polyfills). */
export function b64u(bytes: Uint8Array): string {
  let out = '';
  for (let i = 0; i < bytes.length; i += 3) {
    const b0 = bytes[i] as number;
    const b1 = bytes[i + 1];
    const b2 = bytes[i + 2];
    out += B64[b0 >> 2];
    out += B64[((b0 & 3) << 4) | ((b1 ?? 0) >> 4)];
    if (b1 !== undefined) {
      out += B64[((b1 & 15) << 2) | ((b2 ?? 0) >> 6)];
    }
    if (b2 !== undefined) {
      out += B64[b2 & 63];
    }
  }
  return out;
}

export function fromB64u(s: string): Uint8Array {
  const clean = s.replace(/=+$/, '');
  const out = new Uint8Array(Math.floor((clean.length * 3) / 4));
  let buf = 0;
  let bits = 0;
  let j = 0;
  for (const ch of clean) {
    const v = B64_LOOKUP[ch];
    if (v === undefined) {
      throw new Error(`invalid base64url character ${JSON.stringify(ch)}`);
    }
    buf = (buf << 6) | v;
    bits += 6;
    if (bits >= 8) {
      bits -= 8;
      out[j++] = (buf >> bits) & 0xff;
    }
  }
  return out.subarray(0, j);
}

/** UTF-8 encode/decode implemented here because Hermes does not ship TextDecoder. */
export function utf8(s: string): Uint8Array {
  const out: number[] = [];
  for (const ch of s) {
    let c = ch.codePointAt(0) as number;
    if (c < 0x80) {
      out.push(c);
    } else if (c < 0x800) {
      out.push(0xc0 | (c >> 6), 0x80 | (c & 63));
    } else if (c < 0x10000) {
      out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    } else {
      c = Math.min(c, 0x10ffff);
      out.push(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    }
  }
  return Uint8Array.from(out);
}

export function fromUtf8(b: Uint8Array): string {
  let s = '';
  for (let i = 0; i < b.length; ) {
    const c = b[i++] as number;
    let cp: number;
    if (c < 0x80) {
      cp = c;
    } else if (c >= 0xf0) {
      cp = ((c & 7) << 18) | (((b[i++] as number) & 63) << 12) | (((b[i++] as number) & 63) << 6) |
        ((b[i++] as number) & 63);
    } else if (c >= 0xe0) {
      cp = ((c & 15) << 12) | (((b[i++] as number) & 63) << 6) | ((b[i++] as number) & 63);
    } else if (c >= 0xc0) {
      cp = ((c & 31) << 6) | ((b[i++] as number) & 63);
    } else {
      throw new Error('invalid UTF-8');
    }
    s += String.fromCodePoint(cp);
  }
  return s;
}

export function concat(...parts: Uint8Array[]): Uint8Array {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
}

export function equal(a: Uint8Array, b: Uint8Array): boolean {
  if (a.length !== b.length) {
    return false;
  }
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= (a[i] as number) ^ (b[i] as number);
  }
  return diff === 0;
}

export function hex(b: Uint8Array): string {
  return Array.from(b, x => x.toString(16).padStart(2, '0')).join('');
}

export const sha256 = (b: Uint8Array): Uint8Array => nobleSha256(b);
export const randomBytes = (n: number): Uint8Array => nobleRandom(n);

export function uuidToBytes(uuid: string): Uint8Array {
  const h = uuid.replace(/-/g, '');
  if (!/^[0-9a-fA-F]{32}$/.test(h)) {
    throw new Error(`invalid uuid ${uuid}`);
  }
  const out = new Uint8Array(16);
  for (let i = 0; i < 16; i++) {
    out[i] = parseInt(h.slice(i * 2, i * 2 + 2), 16);
  }
  return out;
}

export function bytesToUuid(b: Uint8Array): string {
  const h = hex(b);
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/** RFC 4122 v4 UUID from a CSPRNG (used for idempotency keys). */
export function uuidv4(): string {
  const b = randomBytes(16);
  b[6] = ((b[6] as number) & 0x0f) | 0x40;
  b[8] = ((b[8] as number) & 0x3f) | 0x80;
  return bytesToUuid(b);
}
