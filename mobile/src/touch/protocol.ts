/**
 * Touch to pay, with or without internet. Full description and threat notes: docs/TOUCH.md.
 *
 *   payer                                          payee (the one being paid)
 *   1 HELLO   throwaway key, nonce        ->
 *                                         <-   2 OFFER   throwaway key, {card, request, signature}
 *     checks our signature on the card, the phone's signature over this very conversation, and the block list;
 *     shows name + amount; the owner has confirmed (or confirms now) with fingerprint / face
 *   3 PAY     {allowance, signed token, payer's card} ->
 *                                              checks both signatures, amount, block list; stores it
 *                                         <-   4 RECEIPT signed by the payee's phone
 *
 * Messages 2 to 4 are encrypted. The payer always starts and never answers, so nobody can pull money out of a phone in
 * a pocket. If the phones part after 3 but before 4, touching again re-sends the same token: it can only count once.
 */
import {bytesToUuid, concat, equal, fromB64u, b64u, hex, randomBytes, sha256, utf8, uuidToBytes} from '../lib/bytes';
import {CborValue, decode, encode, isTextMap} from '../lib/cbor';
import type {Signer} from '../lib/cose';
import {openExchange, verify} from '../lib/curve';
import type {OfflineBundle} from '../offline/types';
import type {OfflineVerifier} from '../offline/verifier';
import {Blocklist, Identity, ServerKey, TouchError, verifyCard} from './identity';
import type {TouchLink} from './radio';
import {SecureChannel, transcript} from './session';

export {TouchError} from './identity';

const T_HELLO = 1;
const T_OFFER = 2;
const T_PAY = 3;
const T_RECEIPT = 4;
const T_ERROR = 9;
const REQUEST_TTL_S = 300;
/** Longest an answer may take. Radio plus two signatures is well under a second; more smells like a relay. */
const ANSWER_MS = {nfc: 1500, ble: 4000, demo: 4000} as const;

type Map_ = {[k: string]: CborValue};

export interface PayeeRequest {
  /** Minor units; null lets the payer decide. */
  amount: number | null;
  currency: string;
  reference?: string;
  /** A till order this payment settles. */
  orderId?: string;
}

export interface Offer {
  payee: Identity;
  amount: number | null;
  currency: string;
  reference: string;
  orderId: string | null;
  /** Bytes for the woven pattern; the payee's screen shows the same one. */
  pattern: Uint8Array;
  sessionId: Uint8Array;
}

export interface Receipt {
  tokenHash: string;
  at: number;
  /** The payee phone's signature: proof for a dispute that they got the money. */
  signature: string;
}

function map(bytes: Uint8Array): Map_ {
  let v: CborValue;
  try {
    v = decode(bytes);
  } catch {
    throw new TouchError('MALFORMED', 'The other phone sent something unreadable');
  }
  if (!isTextMap(v)) {
    throw new TouchError('MALFORMED', 'The other phone sent something unreadable');
  }
  return v;
}

function bytesOf(v: CborValue | undefined, length?: number): Uint8Array {
  if (!(v instanceof Uint8Array) || (length !== undefined && v.length !== length)) {
    throw new TouchError('MALFORMED', 'The other phone sent something unreadable');
  }
  return v;
}

const offerText = (hash: Uint8Array, request: Uint8Array): Uint8Array =>
  concat(utf8('bilyon-touch-offer-v1'), hash, sha256(request));
const receiptText = (session: Uint8Array, tokenHash: Uint8Array, at: number): Uint8Array =>
  concat(utf8('bilyon-touch-receipt-v1'), session, tokenHash, utf8(String(at)));
const errorMessage = (code: string): Uint8Array => encode({t: T_ERROR, code});

const PROBLEMS: Record<string, string> = {
  NOT_FOR_ME: 'This payment was made out to someone else.',
  BAD_TOKEN_SIGNATURE: 'Their payment isn\'t genuine.',
  BAD_ALLOWANCE_SIGNATURE: 'Their payment isn\'t genuine.',
  ALLOWANCE_EXPIRED: 'Their offline money has expired. They need to load it again with internet.',
  TOKEN_EXPIRED: 'This payment is too old. Try again.',
  DOUBLE_SPEND: 'This money was already spent.',
  CAP_EXCEEDED: 'They don\'t have that much offline money.',
  WRONG_AMOUNT: 'The amount doesn\'t match what was asked.',
  CURRENCY_MISMATCH: 'That\'s a different currency.',
  BLOCKED: 'Bilyon has blocked the other phone.',
  EXPIRED: 'The request ran out. Start again.',
  BUSY: 'The other phone is busy. Try again.',
};
export const problemText = (code: string): string => PROBLEMS[code] ?? 'That didn\'t work. Hold the phones together again.';

// ---------------------------------------------------------------- payee

export interface Taken {
  amount: number;
  currency: string;
  tokenHash: string;
  /** From the card we signed for the payer; null if they didn't show one. */
  payer: Identity | null;
  bundle: OfflineBundle;
  again: boolean;
}

export interface PayeeDeps {
  card: Uint8Array;
  signer: Signer;
  verifier: OfflineVerifier;
  server: ServerKey;
  blocked: Blocklist;
  now?: () => number;
}

export interface PayeeEvents {
  /** A phone is connected; draw the shared pattern. */
  onConnected?(pattern: Uint8Array): void;
  /** Money is on this phone. `again`: we had this one already and only repeated the receipt; don't count it twice. */
  onPaid?(p: Taken): void;
  onProblem?(code: string): void;
}

export class TouchPayee {
  private channel: SecureChannel | null = null;
  private link: string | null = null;
  private readonly expiresAt: number;
  private paid = false;

  constructor(private readonly deps: PayeeDeps, private readonly request: PayeeRequest,
              private readonly events: PayeeEvents = {}) {
    this.expiresAt = this.now() + REQUEST_TTL_S;
  }

  private now(): number {
    return this.deps.now?.() ?? Math.floor(Date.now() / 1000);
  }

  /** Answer one message from the phone touching ours. Never throws: problems go back as an error message. */
  async answer(message: Uint8Array, linkId: string): Promise<Uint8Array> {
    try {
      const m = map(message);
      if (m.t === T_HELLO) {
        return await this.offer(message, m, linkId);
      }
      if (m.t === T_PAY && this.channel && this.link === linkId) {
        return await this.pay(m);
      }
      throw new TouchError('MALFORMED', 'Unexpected message');
    } catch (e) {
      const code = e instanceof TouchError ? e.code : 'FAILED';
      this.events.onProblem?.(code);
      return errorMessage(code);
    }
  }

  private async offer(hello: Uint8Array, m: Map_, linkId: string): Promise<Uint8Array> {
    if (m.v !== 1) {
      throw new TouchError('VERSION', 'The other phone needs a newer Bilyon app');
    }
    if (this.now() > this.expiresAt) {
      throw new TouchError('EXPIRED', 'This request ran out');
    }
    const theirs = bytesOf(m.e, 65);
    bytesOf(m.n, 16);
    const mine = openExchange();
    const pub = mine.pub;
    const hash = transcript(hello, pub);
    const channel = new SecureChannel('payee', mine, theirs, hash);
    const request = writeRequest(this.request, this.expiresAt);
    const signature = await this.deps.signer.sign(offerText(hash, request), 'Bilyon');
    this.channel = channel;
    this.link = linkId;
    this.events.onConnected?.(channel.pattern);
    return encode({t: T_OFFER, e: pub, c: channel.seal(encode({card: this.deps.card, req: request, sig: signature}))});
  }

  private async pay(m: Map_): Promise<Uint8Array> {
    const channel = this.channel as SecureChannel;
    const body = map(channel.open(bytesOf(m.c)));
    const taken = await takePayment(this.deps, this.request, this.paid, body);
    if ('code' in taken) {
      return this.refuse(channel, taken.code);
    }
    this.paid ||= !taken.again;
    const at = this.now();
    const hash = sha256(fromB64u(taken.bundle.token));
    const signature = await this.deps.signer.sign(receiptText(channel.sessionId, hash, at), 'Bilyon');
    this.events.onPaid?.(taken);
    return encode({t: T_RECEIPT, c: channel.seal(encode({ok: true, h: hash, at, sig: signature}))});
  }

  private refuse(channel: SecureChannel, code: string): Uint8Array {
    this.events.onProblem?.(code);
    return encode({t: T_RECEIPT, c: channel.seal(encode({ok: false, code}))});
  }
}

/**
 * The checks behind "you've been paid", shared by touch and QR. The same token twice means our receipt got lost: it is
 * confirmed again but not counted again. One request takes one payment.
 */
export async function takePayment(deps: PayeeDeps, request: PayeeRequest, paid: boolean, body: Map_):
  Promise<Taken | {code: string}> {
  const bundle: OfflineBundle = {allowance: b64u(bytesOf(body.al)), token: b64u(bytesOf(body.tk))};
  const seen = deps.verifier.check(bundle);
  if (!seen.ok) {
    return {code: seen.reason};
  }
  let payer: Identity | null = null;
  if (body.fr instanceof Uint8Array) {
    try {
      const who = verifyCard(body.fr, deps.server, deps.blocked, deps.now?.() ?? Math.floor(Date.now() / 1000));
      payer = who.id === seen.payerId ? who : null;
    } catch {
      payer = null; // the money is good either way; we just can't vouch for the name
    }
  }
  const out = {amount: seen.amount, currency: seen.currency, tokenHash: seen.tokenHash, payer, bundle};
  if (await deps.verifier.has(seen.tokenHash)) {
    return {...out, again: true};
  }
  if (paid) {
    return {code: 'EXPIRED'};
  }
  if ((request.amount !== null && seen.amount !== request.amount) || seen.currency !== request.currency) {
    return {code: 'WRONG_AMOUNT'};
  }
  if (deps.blocked.has(seen.payerKid)) {
    return {code: 'BLOCKED'};
  }
  const r = await deps.verifier.accept(bundle);
  return r.ok ? {...out, again: false} : {code: r.reason};
}

// ---------------------------------------------------------------- payer

export interface PayerDeps {
  server: ServerKey;
  blocked: Blocklist;
  /** Our own ids (never pay yourself) and the card that tells them who paid. */
  me: {ids: readonly string[]; card: Uint8Array | null};
  now?: () => number;
}

/** One conversation with one phone, from the payer's side. */
export class TouchPayer {
  private channel: SecureChannel | null = null;
  private offered: Offer | null = null;

  constructor(private readonly deps: PayerDeps, private readonly link: TouchLink) {}

  private now(): number {
    return this.deps.now?.() ?? Math.floor(Date.now() / 1000);
  }

  private async ask(message: Uint8Array): Promise<Map_> {
    let reply: Uint8Array;
    try {
      reply = await this.link.exchange(message, ANSWER_MS[this.link.medium]);
    } catch (e) {
      throw e instanceof TouchError ? e : new TouchError('PARTED', 'The phones moved apart. Hold them together again.');
    }
    const m = map(reply);
    if (m.t === T_ERROR) {
      const code = String(m.code);
      throw new TouchError(code, problemText(code));
    }
    return m;
  }

  /** Steps 1 and 2: who are they, and what do they want? */
  async meet(): Promise<Offer> {
    const mine = openExchange();
    const hello = encode({t: T_HELLO, v: 1, e: mine.pub, n: randomBytes(16)});
    const m = await this.ask(hello);
    if (m.t !== T_OFFER) {
      throw new TouchError('MALFORMED', 'The other phone sent something unreadable');
    }
    const theirs = bytesOf(m.e, 65);
    const hash = transcript(hello, theirs);
    const channel = new SecureChannel('payer', mine, theirs, hash);
    const body = map(channel.open(bytesOf(m.c)));
    const payee = verifyCard(bytesOf(body.card), this.deps.server, this.deps.blocked, this.now());
    const raw = bytesOf(body.req);
    // Their phone's own key signed *this* conversation, including the key we just made up. A copied card, or
    // somebody sitting between us, can't produce that.
    if (!verify(payee.deviceKey, offerText(hash, raw), bytesOf(body.sig, 64))) {
      throw new TouchError('NOT_THEIR_PHONE', 'This phone can\'t prove who it is. Don\'t pay it.');
    }
    const request = readRequest(map(raw), payee, this.deps.me.ids, this.now());
    this.channel = channel;
    this.offered = {payee, ...request, pattern: channel.pattern, sessionId: channel.sessionId};
    return this.offered;
  }

  /** Steps 3 and 4: hand over the signed payment, get the signed receipt. */
  async pay(bundle: OfflineBundle): Promise<Receipt> {
    const channel = this.channel;
    const offer = this.offered;
    if (!channel || !offer) {
      throw new TouchError('NOT_READY', 'Touch the phones first');
    }
    const token = fromB64u(bundle.token);
    const m = await this.ask(encode({t: T_PAY, c: channel.seal(encode({
      al: fromB64u(bundle.allowance), tk: token, ...(this.deps.me.card ? {fr: this.deps.me.card} : {})}))}));
    if (m.t !== T_RECEIPT) {
      throw new TouchError('MALFORMED', 'The other phone sent something unreadable');
    }
    const r = map(channel.open(bytesOf(m.c)));
    if (r.ok !== true) {
      const code = String(r.code);
      throw new TouchError(code, problemText(code));
    }
    const hash = bytesOf(r.h, 32);
    const at = Number(r.at);
    const signature = bytesOf(r.sig, 64);
    if (!equal(hash, sha256(token)) || !verify(offer.payee.deviceKey, receiptText(channel.sessionId, hash, at),
      signature)) {
      throw new TouchError('BAD_RECEIPT', 'Their phone sent a receipt we can\'t trust');
    }
    return {tokenHash: hex(hash), at, signature: b64u(signature)};
  }
}

function readRequest(req: Map_, payee: Identity, mine: readonly string[], now: number):
  Pick<Offer, 'amount' | 'currency' | 'reference' | 'orderId'> {
  const amount = Number(req.a);
  if (!Number.isSafeInteger(amount) || amount < 0 || typeof req.c !== 'string' || !/^[A-Z]{3}$/.test(req.c)) {
    throw new TouchError('MALFORMED', 'The other phone sent something unreadable');
  }
  if (Number(req.x) < now - 60) {
    throw new TouchError('EXPIRED', problemText('EXPIRED'));
  }
  if (mine.includes(payee.id)) {
    throw new TouchError('SELF', payee.kind === 'business' ? 'That\'s your own shop.' : 'That\'s your own wallet.');
  }
  return {amount: amount || null, currency: req.c, reference: String(req.r ?? ''),
    orderId: req.o instanceof Uint8Array && req.o.length === 16 ? bytesToUuid(req.o) : null};
}

const writeRequest = (r: PayeeRequest, expiresAt: number): Uint8Array =>
  encode({a: r.amount ?? 0, c: r.currency, x: expiresAt, r: (r.reference ?? '').slice(0, 40),
    ...(r.orderId ? {o: uuidToBytes(r.orderId)} : {})});

// ---------------------------------------------------------------- the same thing with two QR codes

/** Payee: "pay me this", signed like a touch offer. Good for five minutes. */
export async function qrOffer(deps: PayeeDeps, request: PayeeRequest): Promise<string> {
  const nonce = randomBytes(16);
  const req = writeRequest(request, (deps.now?.() ?? Math.floor(Date.now() / 1000)) + REQUEST_TTL_S);
  const signature = await deps.signer.sign(offerText(transcript(utf8('qr'), nonce), req), 'Bilyon');
  return `bilyon-offline:o:${b64u(encode({n: nonce, card: deps.card, req, sig: signature}))}`;
}

/** Payer: read and check the payee's code. */
export function readQrOffer(text: string, deps: PayerDeps): Offer {
  const m = map(fromB64u(text.replace(/^bilyon-offline:o:/, '')));
  const now = deps.now?.() ?? Math.floor(Date.now() / 1000);
  const hash = transcript(utf8('qr'), bytesOf(m.n, 16));
  const payee = verifyCard(bytesOf(m.card), deps.server, deps.blocked, now);
  const raw = bytesOf(m.req);
  if (!verify(payee.deviceKey, offerText(hash, raw), bytesOf(m.sig, 64))) {
    throw new TouchError('NOT_THEIR_PHONE', 'This phone can\'t prove who it is. Don\'t pay it.');
  }
  return {payee, ...readRequest(map(raw), payee, deps.me.ids, now), pattern: hash.slice(0, 8),
    sessionId: hash.slice(8, 24)};
}

/** Payer: the signed payment as a code for the payee to scan. */
export const qrPayment = (bundle: OfflineBundle, card: Uint8Array | null): string =>
  `bilyon-offline:p:${b64u(encode({al: fromB64u(bundle.allowance), tk: fromB64u(bundle.token),
    ...(card ? {fr: card} : {})}))}`;

/** Payee: check the scanned payment and keep it. */
export async function takeQrPayment(text: string, deps: PayeeDeps, request: PayeeRequest): Promise<Taken> {
  let body: Map_;
  try {
    body = map(fromB64u(text.replace(/^bilyon-offline:p:/, '')));
  } catch {
    throw new TouchError('MALFORMED', 'That isn\'t a Bilyon payment code.');
  }
  const r = await takePayment(deps, request, false, body);
  if ('code' in r) {
    throw new TouchError(r.code, problemText(r.code));
  }
  return r;
}

/** Was this payment refused for good (don't re-send), or did the phones just part (touch again)? */
export const isParted = (e: unknown): boolean => e instanceof TouchError && (e.code === 'PARTED' || e.code === 'TAMPERED');
