/**
 * When a touch may go straight through, and when it needs more than the fingerprint. The rules are the ones contactless
 * cards use: small amounts pass, and after a few of them, or once they add up, the PIN is asked for again.
 */
import type {KeyValueStore} from '../offline/types';
import type {Offer} from './protocol';

export interface TouchRules {
  /** Up to here the payment completes the moment the phones touch. */
  instant: number;
  /** Above this, fingerprint / face and then the PIN. */
  pinAbove: number;
  /** Instant payments in a row before the PIN is wanted again. */
  maxCount: number;
  maxTotal: number;
}

/** Birr, in cents. The server caps a single touch at 1,000 birr whatever the phone says. */
export const RULES: TouchRules = {instant: 300_00, pinAbove: 500_00, maxCount: 5, maxTotal: 1_000_00};

const KEY = 'bilyon.touch.sincePin';

export interface Need {
  /** The payer has to look and say yes (unknown person, larger sum, or no amount set). */
  ask: boolean;
  amount: boolean;
  pin: boolean;
}

export class TouchLimits {
  constructor(private readonly store: KeyValueStore, private readonly rules: TouchRules = RULES) {}

  private async since(): Promise<{count: number; total: number}> {
    const raw = await this.store.getItem(KEY);
    return raw ? (JSON.parse(raw) as {count: number; total: number}) : {count: 0, total: 0};
  }

  async needPin(amount: number): Promise<boolean> {
    const s = await this.since();
    return amount > this.rules.pinAbove || s.count >= this.rules.maxCount || s.total + amount > this.rules.maxTotal;
  }

  /** `pinDone`: the PIN was already typed for this payment. */
  async needs(offer: Pick<Offer, 'amount' | 'payee'>, known: boolean, pinDone = false): Promise<Need> {
    if (offer.amount === null) {
      return {ask: true, amount: true, pin: false};
    }
    const pin = !pinDone && await this.needPin(offer.amount);
    return {amount: false, pin, ask: pin || offer.amount > this.rules.instant || !(offer.payee.verified || known)};
  }

  async paid(amount: number, withPin: boolean): Promise<void> {
    const s = withPin ? {count: 0, total: 0} : await this.since();
    await this.store.setItem(KEY, JSON.stringify(withPin ? s : {count: s.count + 1, total: s.total + amount}));
  }
}
