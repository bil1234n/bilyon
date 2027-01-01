/**
 * The paying phone, step by step. The screen only draws `stage`.
 *
 *   ready -> (fingerprint / face) -> seeking -> touch -> [asking] -> paying -> paid
 *                                                                          \-> unconfirmed -> touch again -> paid
 */
import type {LocalPin} from '../auth/localPin';
import {fromB64u} from '../lib/bytes';
import type {OneSignature} from '../native/types';
import type {OfflineBundle} from '../offline/types';
import type {OfflineWallet} from '../offline/wallet';
import {TouchError} from './identity';
import type {Need, TouchLimits} from './limits';
import {isParted, Offer, PayerDeps, Receipt, TouchPayer} from './protocol';
import type {TouchLink, TouchRadio} from './radio';

/** A fingerprint / face match is good for this long. */
export const ARMED_MS = 60_000;

export type PayStage =
  | {at: 'ready'; note?: string}
  | {at: 'seeking'; until: number; note?: string}
  | {at: 'meeting'}
  | {at: 'asking'; offer: Offer; need: Need; note?: string}
  | {at: 'paying'; offer: Offer; amount: number}
  | {at: 'unconfirmed'; offer: Offer; amount: number; note: string}
  | {at: 'paid'; offer: Offer; amount: number; receipt: Receipt}
  /** Not enough money on this phone: load some more, then touch again. */
  | {at: 'short'; offer: Offer; amount: number; missing: number};

export interface TouchPayDeps {
  wallet: OfflineWallet;
  radio: TouchRadio;
  limits: TouchLimits;
  localPin: LocalPin | null;
  /** Have we paid this person or shop before? */
  known(payeeId: string): boolean;
  nowMs?: () => number;
}

export class TouchPay {
  stage: PayStage = {at: 'ready'};
  private match: OneSignature | null = null;
  /** The PIN stood in for the fingerprint, so it isn't asked for twice. */
  private byPin = false;
  private stopRadio: (() => void) | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private busy = false;
  private closed = false;
  private payer: TouchPayer | null = null;
  /** Signed but not acknowledged. Only ever re-sent to the same payee. */
  private pending: {bundle: OfflineBundle; offer: Offer; amount: number; withPin: boolean} | null = null;

  constructor(private readonly d: TouchPayDeps, private readonly onStage: (s: PayStage) => void) {}

  private set(s: PayStage): void {
    if (!this.closed) {
      this.stage = s;
      this.onStage(s);
    }
  }

  private get payerDeps(): PayerDeps {
    const {wallet} = this.d;
    const person = wallet.cards.find(c => c.kind === 'person');
    return {server: wallet.server, blocked: wallet.blocked, now: wallet.now,
      me: {ids: wallet.cards.filter(c => c.own).map(c => c.id), card: person ? fromB64u(person.card) : null}};
  }

  /** Fingerprint / face first (or the PIN, on a phone without them). After that, one touch is all it takes. */
  async arm(reason = 'Get ready to pay by touch', pin?: string): Promise<void> {
    if (this.stage.at !== 'ready') {
      return;
    }
    if (pin !== undefined) {
      const problem = await this.pinProblem(pin);
      if (problem) {
        throw new TouchError('PIN', problem);
      }
    }
    this.match = await this.d.wallet.authorize(reason, pin !== undefined);
    this.byPin = pin !== undefined;
    const until = (this.d.nowMs?.() ?? Date.now()) + ARMED_MS;
    this.timer = setTimeout(() => this.timeUp(), ARMED_MS);
    this.set({at: 'seeking', until});
    await this.seek();
  }

  private async pinProblem(pin: string): Promise<string | null> {
    const r = this.d.localPin ? await this.d.localPin.check(pin) : 'unset';
    return r === 'ok' ? null : r === 'locked' ? 'Too many wrong PINs. Connect to the internet and sign in again.'
      : r === 'unset' ? 'Sign in once with your PIN and internet to use it offline.'
        : `Wrong PIN. ${r.left} ${r.left === 1 ? 'try' : 'tries'} left.`;
  }

  private async seek(): Promise<void> {
    if (!this.stopRadio && !this.closed) {
      const stop = await this.d.radio.seek(link => void this.onLink(link));
      if (this.closed) {
        stop();
      } else {
        this.stopRadio = stop;
      }
    }
  }

  private timeUp(): void {
    if (this.pending || this.stage.at === 'paying' || this.stage.at === 'paid') {
      return;
    }
    this.disarm();
    this.set({at: 'ready', note: 'That took over a minute, so we stopped. Confirm again when you\'re ready.'});
  }

  private disarm(): void {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.match?.discard();
    this.match = null;
    this.stopRadio?.();
    this.stopRadio = null;
    this.payer = null;
  }

  private async onLink(link: TouchLink): Promise<void> {
    if (this.busy || this.closed || (this.stage.at !== 'seeking' && this.stage.at !== 'unconfirmed')) {
      link.close();
      return;
    }
    this.busy = true;
    const before = this.stage;
    try {
      if (!this.pending) {
        this.set({at: 'meeting'});
      }
      const payer = new TouchPayer(this.payerDeps, link);
      const offer = await payer.meet();
      this.payer = payer;
      if (this.pending) {
        await this.resend(offer);
        return;
      }
      if (offer.currency !== this.d.wallet.limits.currency) {
        throw new TouchError('CURRENCY_MISMATCH', `They asked for ${offer.currency}. Offline money is in ${
          this.d.wallet.limits.currency}.`);
      }
      const need = await this.d.limits.needs(offer, this.d.known(offer.payee.id), this.byPin);
      if (need.ask) {
        this.set({at: 'asking', offer, need});
      } else {
        await this.send(offer, offer.amount as number, this.byPin);
      }
    } catch (e) {
      const note = e instanceof Error ? e.message : String(e);
      if (this.pending) {
        this.set({at: 'unconfirmed', offer: this.pending.offer, amount: this.pending.amount, note});
      } else if (before.at === 'seeking' && this.match) {
        this.set({...before, note});
      } else {
        this.disarm();
        this.set({at: 'ready', note});
      }
    } finally {
      this.busy = false;
    }
  }

  /** The person looked at the name and the amount and said yes. */
  async approve(o: {amount?: number; pin?: string} = {}): Promise<void> {
    const s = this.stage;
    if (s.at !== 'asking' || this.busy) {
      return;
    }
    const amount = s.offer.amount ?? o.amount;
    if (!amount) {
      this.set({...s, note: 'Enter an amount.'});
      return;
    }
    const {limits} = this.d.wallet;
    if (amount > limits.per_payment) {
      this.set({...s, note: 'That\'s more than one touch can pay.'});
      return;
    }
    const pin = !this.byPin && (s.need.pin || await this.d.limits.needPin(amount));
    if (pin) {
      if (!o.pin) {
        this.set({...s, need: {...s.need, pin: true}, note: undefined});
        return;
      }
      const problem = await this.pinProblem(o.pin);
      if (problem) {
        this.set({...s, need: {...s.need, pin: true}, note: problem});
        return;
      }
    }
    this.busy = true;
    try {
      await this.send(s.offer, amount, pin || this.byPin);
    } catch (e) {
      this.disarm();
      this.set({at: 'ready', note: e instanceof Error ? e.message : String(e)});
    } finally {
      this.busy = false;
    }
  }

  private async send(offer: Offer, amount: number, withPin: boolean): Promise<void> {
    if (!this.match) {
      throw new TouchError('NOT_READY', 'Confirm again, then touch.');
    }
    const missing = amount - this.d.wallet.available(offer.currency);
    if (missing > 0) {
      this.disarm();
      this.set({at: 'short', offer, amount, missing});
      return;
    }
    this.set({at: 'paying', offer, amount});
    const signer = this.match;
    this.match = null; // one match, one signature
    const bundle = await this.d.wallet.vault.mint(offer.payee.id, amount, offer.currency,
      {signer, session: offer.sessionId, orderId: offer.orderId});
    this.pending = {bundle, offer, amount, withPin};
    await this.deliver();
  }

  private async resend(offer: Offer): Promise<void> {
    const p = this.pending as NonNullable<typeof this.pending>;
    if (offer.payee.id !== p.offer.payee.id) {
      throw new TouchError('DIFFERENT_PHONE', `That's not ${p.offer.payee.name}'s phone.`);
    }
    await this.deliver();
  }

  private async deliver(): Promise<void> {
    const p = this.pending as NonNullable<typeof this.pending>;
    try {
      const receipt = await (this.payer as TouchPayer).pay(p.bundle);
      this.pending = null;
      await this.d.wallet.vault.confirm(p.bundle, {name: p.offer.payee.name, at: receipt.at, signature: receipt.signature});
      await this.d.limits.paid(p.amount, p.withPin);
      await this.d.wallet.keep(p.bundle, 'payer');
      this.disarm();
      this.set({at: 'paid', offer: p.offer, amount: p.amount, receipt});
    } catch (e) {
      if (!isParted(e)) {
        // Refused for good. It's signed, so it stays reserved; it returns by itself if they never hand it in.
        this.pending = null;
        this.disarm();
        this.set({at: 'ready', note: e instanceof Error ? e.message : String(e)});
        return;
      }
      this.set({at: 'unconfirmed', offer: p.offer, amount: p.amount,
        note: 'The phones moved apart too soon. Touch them again to finish; you can\'t pay twice.'});
      await this.seek();
    }
  }

  /** Back to the start. A signed but unconfirmed payment stays listed under offline money. */
  reset(): void {
    this.pending = null;
    this.disarm();
    this.set({at: 'ready'});
  }

  close(): void {
    this.closed = true;
    this.disarm();
  }
}
