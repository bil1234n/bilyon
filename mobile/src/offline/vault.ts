/**
 * Payer-side offline token vault.
 *
 * Holds server-signed allowances and mints COSE payment tokens with the hardware key. The sequence number
 * and local spend are persisted *before* the biometric signature is requested (write-ahead), so a crash or
 * app kill mid-signature can never cause the same `seq` to be signed twice - which the server would treat
 * as a double-spend and freeze the device. A cancelled biometric burns the seq (gaps are harmless) but
 * rolls back the local spend. Once a signature exists the money counts as spent, even if the other phone says it
 * refused it: they could be lying and hand it in later. What really wasn't used comes back when the allowance ends.
 */
import {b64u, bytesToUuid, fromB64u, randomBytes, uuidToBytes} from '../lib/bytes';
import {parseSign1, sign1, Signer} from '../lib/cose';
import {ALLOWANCE_TYP, KeyValueStore, OfflineBundle, TOKEN_TYP} from './types';

export interface StoredAllowance {
  id: string;
  cose: string;
  currency: string;
  cap: number;
  issuedAt: number; // unix seconds
  expiresAt: number;
  kid: string;
  nextSeq: number;
  spent: number;
}

/** The payee phone's signed word that it has the money. */
export interface SentReceipt {
  name: string;
  at: number;
  signature: string;
}

export interface SentToken {
  /** Missing while the payment is signed but not acknowledged. */
  receipt?: SentReceipt;
  bundle: OfflineBundle;
  payeeId: string;
  amount: number;
  currency: string;
  seq: number;
  at: number;
}

export class VaultError extends Error {
  constructor(public readonly code: string, message: string) {
    super(message);
  }
}

const KEY = 'bilyon.vault.v1';

export class OfflineVault {
  private allowances: StoredAllowance[] = [];
  private sent: SentToken[] = [];
  private loaded = false;
  private chain: Promise<unknown> = Promise.resolve();

  constructor(private readonly store: KeyValueStore, private readonly signer: Signer,
              private readonly now: () => number = () => Math.floor(Date.now() / 1000)) {}

  async load(): Promise<void> {
    const raw = await this.store.getItem(KEY);
    if (raw) {
      const s = JSON.parse(raw) as {allowances: StoredAllowance[]; sent: SentToken[]};
      this.allowances = s.allowances;
      this.sent = s.sent;
    }
    this.loaded = true;
  }

  private async save(): Promise<void> {
    await this.store.setItem(KEY, JSON.stringify({allowances: this.allowances, sent: this.sent}));
  }

  /** Serialise mutations: two quick taps must not race on nextSeq. */
  private exclusive<T>(fn: () => Promise<T>): Promise<T> {
    const run = this.chain.then(fn, fn);
    this.chain = run.catch(() => undefined);
    return run;
  }

  async addAllowance(coseB64u: string): Promise<StoredAllowance> {
    if (!this.loaded) {
      await this.load();
    }
    const {payload, kid} = parseSign1(fromB64u(coseB64u));
    if (payload.typ !== ALLOWANCE_TYP) {
      throw new VaultError('BAD_ALLOWANCE', 'Not an allowance');
    }
    const dpk = payload.dpk;
    if (!(dpk instanceof Uint8Array) || b64u(dpk) !== b64u(this.signer.publicKey)) {
      throw new VaultError('WRONG_DEVICE', 'Allowance was issued to a different device key');
    }
    if (!(payload.aid instanceof Uint8Array) || payload.aid.length !== 16) {
      throw new VaultError('BAD_ALLOWANCE', 'Allowance id missing');
    }
    const id = bytesToUuid(payload.aid);
    if (this.allowances.some(a => a.id === id)) {
      return this.allowances.find(a => a.id === id) as StoredAllowance;
    }
    const a: StoredAllowance = {
      id, cose: coseB64u, currency: String(payload.ccy), cap: Number(payload.cap), issuedAt: Number(payload.iat),
      expiresAt: Number(payload.exp), kid, nextSeq: 1, spent: 0,
    };
    this.allowances.push(a);
    await this.save();
    return a;
  }

  available(currency: string): number {
    const t = this.now();
    return this.allowances
      .filter(a => a.currency === currency && a.expiresAt > t)
      .reduce((n, a) => n + (a.cap - a.spent), 0);
  }

  list(): readonly StoredAllowance[] {
    return this.allowances;
  }

  sentTokens(): readonly SentToken[] {
    return this.sent;
  }

  /**
   * Sign a payment to `payeeId`. Asks for fingerprint / face, unless `signer` is a match that already happened
   * (touch-to-pay confirms first, then touches). `session` ties it to one touch, `orderId` to an open till order.
   */
  mint(payeeId: string, amount: number, currency: string,
       o: {ttlSeconds?: number; signer?: Pick<Signer, 'kid' | 'publicKey' | 'sign'>; session?: Uint8Array;
         orderId?: string | null; note?: string} = {}): Promise<OfflineBundle> {
    return this.exclusive(async () => {
      if (!this.loaded) {
        await this.load();
      }
      if (!Number.isSafeInteger(amount) || amount <= 0) {
        throw new VaultError('INVALID_AMOUNT', 'Amount must be a positive integer');
      }
      const t = this.now();
      const a = this.allowances
        .filter(x => x.currency === currency && x.expiresAt > t && x.cap - x.spent >= amount)
        .sort((x, y) => x.expiresAt - y.expiresAt)[0]; // spend the soonest-expiring allowance first
      if (!a) {
        throw new VaultError('INSUFFICIENT_OFFLINE_FUNDS',
          `Offline balance too low (${this.available(currency)} ${currency} available)`);
      }
      const seq = a.nextSeq;
      a.nextSeq += 1;
      a.spent += amount;
      await this.save(); // write-ahead: seq is burned before any signature exists

      try {
        const token = await sign1({
          v: 1, typ: TOKEN_TYP, aid: uuidToBytes(a.id), seq, nonce: randomBytes(16), payee: uuidToBytes(payeeId),
          amt: amount, ccy: currency, iat: t, exp: t + (o.ttlSeconds ?? 3600),
          ...(o.session ? {sid: o.session} : {}), ...(o.orderId ? {oid: uuidToBytes(o.orderId)} : {}),
        }, o.signer ?? this.signer, o.note ?? 'Pay with offline money');
        const bundle = {allowance: a.cose, token: b64u(token)};
        this.sent.push({bundle, payeeId, amount, currency, seq, at: t});
        await this.save();
        return bundle;
      } catch (e) {
        a.spent -= amount;
        await this.save();
        throw e;
      }
    });
  }

  async confirm(bundle: OfflineBundle, receipt: SentReceipt): Promise<void> {
    await this.exclusive(async () => {
      const s = this.sent.find(x => x.bundle.token === bundle.token);
      if (s) {
        s.receipt = receipt;
        await this.save();
      }
    });
  }

  /** Drop allowances the server has released (after expiry + sync grace). */
  async prune(releasedIds: string[]): Promise<void> {
    this.allowances = this.allowances.filter(a => !releasedIds.includes(a.id));
    await this.save();
  }
}
