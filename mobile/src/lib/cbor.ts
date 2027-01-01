/**
 * Minimal, strict CBOR (RFC 8949) codec covering what COSE and WebAuthn need:
 * unsigned/negative integers, byte & text strings, arrays, maps, tags, booleans, null.
 * Encoding is definite-length with shortest-form heads (deterministic for a given key order).
 */
import {fromUtf8, utf8} from './bytes';

export class Tagged {
  constructor(public readonly tag: number, public readonly value: CborValue) {}
}

export type CborMap = Map<CborValue, CborValue>;
export type CborValue =
  | number
  | string
  | boolean
  | null
  | Uint8Array
  | CborValue[]
  | CborMap
  | {[k: string]: CborValue}
  | Tagged;

function head(major: number, n: number, out: number[]): void {
  if (!Number.isSafeInteger(n) || n < 0) {
    throw new Error(`CBOR length/int out of range: ${n}`);
  }
  const m = major << 5;
  if (n < 24) {
    out.push(m | n);
  } else if (n < 0x100) {
    out.push(m | 24, n);
  } else if (n < 0x10000) {
    out.push(m | 25, n >> 8, n & 0xff);
  } else if (n < 0x100000000) {
    out.push(m | 26, (n >>> 24) & 0xff, (n >>> 16) & 0xff, (n >>> 8) & 0xff, n & 0xff);
  } else {
    const hi = Math.floor(n / 0x100000000);
    const lo = n >>> 0;
    out.push(m | 27, (hi >>> 24) & 0xff, (hi >>> 16) & 0xff, (hi >>> 8) & 0xff, hi & 0xff,
      (lo >>> 24) & 0xff, (lo >>> 16) & 0xff, (lo >>> 8) & 0xff, lo & 0xff);
  }
}

function enc(v: CborValue, out: number[]): void {
  if (v === null) {
    out.push(0xf6);
  } else if (v === true) {
    out.push(0xf5);
  } else if (v === false) {
    out.push(0xf4);
  } else if (typeof v === 'number') {
    if (!Number.isInteger(v)) {
      throw new Error('CBOR floats are not supported (amounts are integer minor units)');
    }
    if (v >= 0) {
      head(0, v, out);
    } else {
      head(1, -1 - v, out);
    }
  } else if (typeof v === 'string') {
    const b = utf8(v);
    head(3, b.length, out);
    for (const x of b) {
      out.push(x);
    }
  } else if (v instanceof Uint8Array) {
    head(2, v.length, out);
    for (const x of v) {
      out.push(x);
    }
  } else if (Array.isArray(v)) {
    head(4, v.length, out);
    v.forEach(x => enc(x, out));
  } else if (v instanceof Tagged) {
    head(6, v.tag, out);
    enc(v.value, out);
  } else if (v instanceof Map) {
    head(5, v.size, out);
    v.forEach((val, key) => {
      enc(key, out);
      enc(val, out);
    });
  } else {
    const entries = Object.entries(v);
    head(5, entries.length, out);
    for (const [k, val] of entries) {
      enc(k, out);
      enc(val, out);
    }
  }
}

export function encode(v: CborValue): Uint8Array {
  const out: number[] = [];
  enc(v, out);
  return Uint8Array.from(out);
}

class Reader {
  pos = 0;
  constructor(private readonly b: Uint8Array) {}
  byte(): number {
    if (this.pos >= this.b.length) {
      throw new Error('CBOR: unexpected end of input');
    }
    return this.b[this.pos++] as number;
  }
  take(n: number): Uint8Array {
    if (this.pos + n > this.b.length) {
      throw new Error('CBOR: truncated');
    }
    const s = this.b.slice(this.pos, this.pos + n);
    this.pos += n;
    return s;
  }
  done(): boolean {
    return this.pos === this.b.length;
  }
}

function readLen(r: Reader, info: number): number {
  if (info < 24) {
    return info;
  }
  if (info === 24) {
    return r.byte();
  }
  if (info === 25) {
    return (r.byte() << 8) | r.byte();
  }
  if (info === 26) {
    return ((r.byte() << 24) >>> 0) + ((r.byte() << 16) | (r.byte() << 8) | r.byte());
  }
  if (info === 27) {
    const hi = ((r.byte() << 24) >>> 0) + ((r.byte() << 16) | (r.byte() << 8) | r.byte());
    const lo = ((r.byte() << 24) >>> 0) + ((r.byte() << 16) | (r.byte() << 8) | r.byte());
    const n = hi * 0x100000000 + lo;
    if (!Number.isSafeInteger(n)) {
      throw new Error('CBOR: integer exceeds 2^53');
    }
    return n;
  }
  throw new Error(`CBOR: indefinite or reserved length (${info}) not supported`);
}

function dec(r: Reader, depth: number): CborValue {
  if (depth > 32) {
    throw new Error('CBOR: nesting too deep');
  }
  const ib = r.byte();
  const major = ib >> 5;
  const info = ib & 31;
  switch (major) {
    case 0:
      return readLen(r, info);
    case 1:
      return -1 - readLen(r, info);
    case 2:
      return r.take(readLen(r, info));
    case 3:
      return fromUtf8(r.take(readLen(r, info)));
    case 4: {
      const n = readLen(r, info);
      const arr: CborValue[] = [];
      for (let i = 0; i < n; i++) {
        arr.push(dec(r, depth + 1));
      }
      return arr;
    }
    case 5: {
      const n = readLen(r, info);
      const m: CborMap = new Map();
      let allText = true;
      for (let i = 0; i < n; i++) {
        const k = dec(r, depth + 1);
        if (typeof k !== 'string') {
          allText = false;
        } else if (k === '__proto__') {
          throw new Error('CBOR: key not allowed');
        }
        if (m.has(k)) {
          throw new Error('CBOR: duplicate map key'); // two readers could pick different values
        }
        m.set(k, dec(r, depth + 1));
      }
      if (allText) {
        const o: {[k: string]: CborValue} = {};
        m.forEach((v, k) => {
          o[k as string] = v;
        });
        return o;
      }
      return m;
    }
    case 6:
      return new Tagged(readLen(r, info), dec(r, depth + 1));
    case 7:
      if (info === 20) {
        return false;
      }
      if (info === 21) {
        return true;
      }
      if (info === 22) {
        return null;
      }
      throw new Error(`CBOR: unsupported simple/float (${info})`);
    default:
      throw new Error('CBOR: bad major type');
  }
}

export function decode(b: Uint8Array): CborValue {
  const r = new Reader(b);
  const v = dec(r, 0);
  if (!r.done()) {
    throw new Error('CBOR: trailing bytes');
  }
  return v;
}

/** Decode the first item and report how many bytes it used (WebAuthn authData embeds a COSE key). */
export function decodePrefix(b: Uint8Array): {value: CborValue; length: number} {
  const r = new Reader(b);
  const value = dec(r, 0);
  return {value, length: r.pos};
}

export function isTextMap(v: CborValue): v is {[k: string]: CborValue} {
  return typeof v === 'object' && v !== null && !(v instanceof Uint8Array) && !Array.isArray(v) &&
    !(v instanceof Map) && !(v instanceof Tagged);
}
