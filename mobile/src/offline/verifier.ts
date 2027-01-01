/**
 * Payee-side offline verification: everything the server will check that can be checked without a network.
 * The payee caches the server's allowance-signing public key while online (GET /v1/offline/server-key).
 * Local ledger of received tokens gives same-payee double-spend detection before the server ever sees them.
 */
import {b64u, bytesToUuid, fromB64u, hex, sha256} from '../lib/bytes';
import {CoseError, verify1} from '../lib/cose';
import {ServerKey, verifyServer} from '../touch/identity';
import {ALLOWANCE_TYP, KeyValueStore, OfflineBundle, TOKEN_TYP} from './types';

export type VerifyResult =
  | {ok: true; tokenHash: string; amount: number; currency: string; payerId: string; payerKid: string; payeeId: string;
    allowanceId: string; seq: number}
  | {ok: false; reason: string};

const CLOCK_SKEW_S = 300;
const KEY = 'bilyon.received.v1';

interface ReceivedIndex {
  tokens: Record<string, {aid: string; seq: number; amount: number}>;
}

export class OfflineVerifier {
  private index: ReceivedIndex = {tokens: {}};
  private loaded = false;

  constructor(private readonly store: KeyValueStore, private readonly serverKey: ServerKey,
              /** The wallets and tills this phone takes payments for. */
              private readonly payeeIds: readonly string[],
              private readonly now: () => number = () => Math.floor(Date.now() / 1000)) {}

  private async load(): Promise<void> {
    if (!this.loaded) {
      const raw = await this.store.getItem(KEY);
      this.index = raw ? (JSON.parse(raw) as ReceivedIndex) : {tokens: {}};
      this.loaded = true;
    }
  }

  check(bundle: OfflineBundle): VerifyResult {
    let allowanceBytes: Uint8Array;
    let tokenBytes: Uint8Array;
    try {
      allowanceBytes = fromB64u(bundle.allowance);
      tokenBytes = fromB64u(bundle.token);
    } catch {
      return {ok: false, reason: 'MALFORMED'};
    }
    let ap;
    try {
      ap = verifyServer(allowanceBytes, this.serverKey);
    } catch (e) {
      return {ok: false, reason: e instanceof CoseError ? 'BAD_ALLOWANCE_SIGNATURE' : 'MALFORMED'};
    }
    const a = ap.payload;
    if (a.typ !== ALLOWANCE_TYP || a.v !== 1) {
      return {ok: false, reason: 'BAD_ALLOWANCE'};
    }
    const dpk = a.dpk;
    if (!(dpk instanceof Uint8Array)) {
      return {ok: false, reason: 'BAD_ALLOWANCE'};
    }
    let tp;
    try {
      tp = verify1(tokenBytes, dpk);
    } catch {
      return {ok: false, reason: 'BAD_TOKEN_SIGNATURE'};
    }
    const t = tp.payload;
    const aid = a.aid as Uint8Array;
    if (tp.kid !== a.kid || t.typ !== TOKEN_TYP || t.v !== 1) {
      return {ok: false, reason: 'BAD_TOKEN'};
    }
    if (!(t.aid instanceof Uint8Array) || b64u(t.aid) !== b64u(aid)) {
      return {ok: false, reason: 'TOKEN_ALLOWANCE_MISMATCH'};
    }
    if (!(t.payee instanceof Uint8Array) || !this.payeeIds.includes(bytesToUuid(t.payee))) {
      return {ok: false, reason: 'NOT_FOR_ME'};
    }
    const amount = t.amt;
    const seq = t.seq;
    if (typeof amount !== 'number' || amount <= 0 || typeof seq !== 'number' || seq < 1) {
      return {ok: false, reason: 'BAD_TOKEN'};
    }
    if (t.ccy !== a.ccy) {
      return {ok: false, reason: 'CURRENCY_MISMATCH'};
    }
    const now = this.now();
    if (Number(a.exp) < now - CLOCK_SKEW_S) {
      return {ok: false, reason: 'ALLOWANCE_EXPIRED'};
    }
    if (Number(t.exp) < now - CLOCK_SKEW_S) {
      return {ok: false, reason: 'TOKEN_EXPIRED'};
    }
    if (Number(t.iat) < Number(a.iat) - CLOCK_SKEW_S || Number(t.iat) > Number(a.exp)) {
      return {ok: false, reason: 'OUTSIDE_ALLOWANCE_WINDOW'};
    }
    if (amount > Number(a.cap)) {
      return {ok: false, reason: 'CAP_EXCEEDED'};
    }
    const tokenHash = hex(sha256(tokenBytes));
    const allowanceId = bytesToUuid(aid);
    return {ok: true, tokenHash, amount, currency: String(t.ccy), payerId: bytesToUuid(a.uid as Uint8Array),
      payerKid: tp.kid, payeeId: bytesToUuid(t.payee), allowanceId, seq};
  }

  /** Did this phone already take this exact payment? (The receipt may have been lost when the phones parted.) */
  async has(tokenHash: string): Promise<boolean> {
    await this.load();
    return !!this.index.tokens[tokenHash];
  }

  /** Verify and record. Rejects a second token with the same (allowance, seq) - a double-spend at this payee -
   *  and tokens that would push this payee's total from one allowance above its cap. */
  async accept(bundle: OfflineBundle): Promise<VerifyResult> {
    await this.load();
    const r = this.check(bundle);
    if (!r.ok) {
      return r;
    }
    const existing = this.index.tokens[r.tokenHash];
    if (existing) {
      return {ok: false, reason: 'ALREADY_RECEIVED'};
    }
    const fromSame = Object.values(this.index.tokens).filter(x => x.aid === r.allowanceId);
    if (fromSame.some(x => x.seq === r.seq)) {
      return {ok: false, reason: 'DOUBLE_SPEND'};
    }
    const cap = Number(verifyServer(fromB64u(bundle.allowance), this.serverKey).payload.cap);
    if (fromSame.reduce((n, x) => n + x.amount, 0) + r.amount > cap) {
      return {ok: false, reason: 'CAP_EXCEEDED'};
    }
    this.index.tokens[r.tokenHash] = {aid: r.allowanceId, seq: r.seq, amount: r.amount};
    await this.store.setItem(KEY, JSON.stringify(this.index));
    return r;
  }
}
