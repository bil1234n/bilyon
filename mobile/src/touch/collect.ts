/** The phone being paid: waits for a touch, checks the money, answers with a signed receipt, queues it to settle. */
import type {IdentityCard} from '../api/client';
import {fromB64u} from '../lib/bytes';
import type {Signer} from '../lib/cose';
import type {OfflineWallet} from '../offline/wallet';
import {PayeeDeps, PayeeRequest, problemText, qrOffer, Taken, takeQrPayment, TouchPayee} from './protocol';
import type {TouchRadio} from './radio';

export type CollectStage =
  | {at: 'idle'}
  | {at: 'waiting'; request: PayeeRequest; note?: string}
  | {at: 'connected'; request: PayeeRequest; pattern: Uint8Array}
  | {at: 'received'; request: PayeeRequest; taken: Taken; pattern: Uint8Array | null};

export class TouchCollect {
  stage: CollectStage = {at: 'idle'};
  private stopRadio: (() => void) | null = null;
  private pattern: Uint8Array | null = null;
  private closed = false;

  constructor(private readonly d: {wallet: OfflineWallet; radio: TouchRadio | null; signer: Signer},
              private readonly onStage: (s: CollectStage) => void) {}

  private set(s: CollectStage): void {
    if (!this.closed) {
      this.stage = s;
      this.onStage(s);
    }
  }

  private deps(card: IdentityCard): PayeeDeps {
    const {wallet} = this.d;
    return {card: fromB64u(card.card), signer: this.d.signer, verifier: wallet.verifier, server: wallet.server,
      blocked: wallet.blocked, now: wallet.now};
  }

  /** Ask for money as `card`: yourself, or the shop whose till you run. */
  async start(card: IdentityCard, request: PayeeRequest): Promise<void> {
    this.stop();
    this.set({at: 'waiting', request});
    if (!this.d.radio) {
      return; // QR only
    }
    const payee = new TouchPayee(this.deps(card), request, {
      onConnected: pattern => {
        this.pattern = pattern;
        if (this.stage.at !== 'received') {
          this.set({at: 'connected', request, pattern});
        }
      },
      onPaid: taken => this.took(request, taken),
      onProblem: code => {
        if (this.stage.at !== 'received') {
          this.set({at: 'waiting', request, note: problemText(code)});
        }
      },
    });
    const stop = await this.d.radio.listen((m, link) => payee.answer(m, link), touching => {
      if (!touching && this.stage.at === 'connected') {
        this.set({at: 'waiting', request, note: 'The phones moved apart. Hold them together a little longer.'});
      }
    });
    if (this.closed) {
      stop();
    } else {
      this.stopRadio = stop;
    }
  }

  private took(request: PayeeRequest, taken: Taken): void {
    if (taken.again && this.stage.at === 'received') {
      return; // they touched again after a lost receipt; nothing new here
    }
    if (!taken.again) {
      void this.d.wallet.keep(taken.bundle, 'payee', taken.payer?.name);
    }
    this.set({at: 'received', request, taken, pattern: this.pattern});
  }

  // ---- no radio: two QR codes
  offerCode(card: IdentityCard, request: PayeeRequest): Promise<string> {
    return qrOffer(this.deps(card), request);
  }

  async scanned(card: IdentityCard, request: PayeeRequest, text: string): Promise<void> {
    this.pattern = null;
    this.took(request, await takeQrPayment(text, this.deps(card), request));
  }

  stop(): void {
    this.stopRadio?.();
    this.stopRadio = null;
    this.pattern = null;
    this.set({at: 'idle'});
  }

  close(): void {
    this.stop();
    this.closed = true;
  }
}
