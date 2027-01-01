import {LocalPin} from '../src/auth/localPin';
import {b64u, fromB64u} from '../src/lib/bytes';
import {decode, encode} from '../src/lib/cbor';
import {kidFor} from '../src/lib/cose';
import {MemoryStore} from '../src/offline/types';
import {Clock, offlineAlias} from '../src/offline/wallet';
import {TouchCollect} from '../src/touch/collect';
import {FramedLink, FrameResponder} from '../src/touch/frames';
import {TouchLimits} from '../src/touch/limits';
import {PayStage, TouchPay} from '../src/touch/pay';
import {Offer, PayeeEvents, PayeeRequest, qrPayment, readQrOffer, TouchPayee, TouchPayer} from '../src/touch/protocol';
import type {TouchLink, TouchRadio} from '../src/touch/radio';
import {openExchange} from '../src/lib/curve';
import {motifsFrom} from '../src/ui/Weave';
import {Bank, Phone} from './helpers/bank';

type Wire = (message: Uint8Array, forward: (m: Uint8Array) => Promise<Uint8Array>) => Promise<Uint8Array>;

/** Two phones held together, with an optional attacker on the wire. */
function link(payee: TouchPayee, wire: Wire = (m, f) => f(m), id = 'link-1'): TouchLink {
  let alive = true;
  return {id, medium: 'demo', get alive() {
    return alive;
  }, close: () => {
    alive = false;
  }, exchange: m => wire(m, x => payee.answer(x, id))};
}

async function payeeOf(phone: Phone, request: PayeeRequest, events: PayeeEvents = {}, card = 0): Promise<TouchPayee> {
  const w = phone.wallet;
  return new TouchPayee({card: fromB64u(w.cards[card]!.card), signer: await phone.device(), verifier: w.verifier,
    server: w.server, blocked: w.blocked, now: w.now}, request, events);
}

function payerOf(phone: Phone, l: TouchLink): TouchPayer {
  const w = phone.wallet;
  return new TouchPayer({server: w.server, blocked: w.blocked, now: w.now,
    me: {ids: w.cards.map(c => c.id), card: fromB64u(w.cards[0]!.card)}}, l);
}

const birr = (n: number): number => n * 100;
const ETB = (n: number | null, more: Partial<PayeeRequest> = {}): PayeeRequest =>
  ({amount: n === null ? null : birr(n), currency: 'ETB', ...more});

async function two(load = birr(1500)): Promise<{bank: Bank; abebe: Phone; liya: Phone}> {
  const bank = new Bank();
  return {bank, abebe: await new Phone(bank, 'Abebe').open(load), liya: await new Phone(bank, 'Liya', {shop: 'Kaldi'}).open()};
}

describe('touch to pay: the conversation', () => {
  it('shows who and how much, moves the money once, and both phones draw the same pattern', async () => {
    const {bank, abebe, liya} = await two();
    abebe.online = false;
    liya.online = false;
    const got: string[] = [];
    let pattern: Uint8Array | null = null;
    const payee = await payeeOf(liya, ETB(120, {reference: 'Table 4'}), {onConnected: p => {
      pattern = p;
    }, onPaid: p => got.push(`${p.amount} from ${p.payer?.name}${p.again ? ' again' : ''}`)});
    const payer = payerOf(abebe, link(payee));
    const offer = await payer.meet();
    expect(offer).toMatchObject({amount: birr(120), currency: 'ETB', reference: 'Table 4',
      payee: {name: 'Liya', verified: true, kind: 'person'}});
    expect(motifsFrom(offer.pattern)).toEqual(motifsFrom(pattern!));
    const bundle = await abebe.wallet.vault.mint(offer.payee.id, birr(120), 'ETB', {session: offer.sessionId});
    const receipt = await payer.pay(bundle);
    expect(got).toEqual([`${birr(120)} from Abebe`]);
    expect(receipt.signature).toHaveLength(86);
    expect(abebe.wallet.available()).toBe(birr(1380));
    // Back online, both hand it in. It counts once.
    abebe.online = true;
    liya.online = true;
    await liya.wallet.keep(bundle, 'payee');
    await liya.wallet.sync(true);
    await abebe.wallet.keep(bundle, 'payer');
    await abebe.wallet.sync(true);
    expect([...bank.settled.keys()]).toHaveLength(1);
  });

  it('keeps working while Bilyon changes its signing key, and forgets a key that leaked', async () => {
    const bank = new Bank();
    bank.alsoTrusted = ['next']; // announced two weeks ahead
    const abebe = await new Phone(bank, 'Abebe').open(birr(1500));
    const liya = await new Phone(bank, 'Liya').open();
    const touch = async (from: Phone, to: Phone): Promise<unknown> => {
      const payer = payerOf(from, link(await payeeOf(to, ETB(50))));
      const offer = await payer.meet();
      return payer.pay(await from.wallet.vault.mint(offer.payee.id, birr(50), 'ETB', {session: offer.sessionId}));
    };
    bank.signingWith = 'next';
    bank.alsoTrusted = ['server'];
    await liya.wallet.refresh(true); // Liya has papers from the new key; Abebe has been offline since before
    await expect(touch(abebe, liya)).resolves.toBeDefined();
    bank.alsoTrusted = []; // the old key leaked: whoever has it could sign anything
    await liya.wallet.refresh(true);
    await expect(touch(abebe, liya)).rejects.toMatchObject({code: 'BAD_ALLOWANCE_SIGNATURE'});
  });

  it('refuses anything changed on the way, in every message', async () => {
    const {abebe, liya} = await two();
    for (const target of [1, 2]) {
      for (const at of ['start', 'middle', 'end']) {
        let n = 0;
        const flip: Wire = async (m, forward) => {
          n += 1;
          const out = await forward(m);
          if (n !== target) {
            return out;
          }
          const bad = out.slice();
          const i = at === 'start' ? 4 : at === 'middle' ? bad.length >> 1 : bad.length - 1;
          bad[i] = bad[i]! ^ 0x40;
          return bad;
        };
        const payer = payerOf(abebe, link(await payeeOf(liya, ETB(5)), flip));
        await expect((async () => {
          const offer = await payer.meet();
          await payer.pay(await abebe.wallet.vault.mint(offer.payee.id, birr(5), 'ETB'));
        })()).rejects.toThrow();
      }
    }
  });

  it('does not believe a copied name card: the phone must hold the key printed on it', async () => {
    const {abebe, liya, bank} = await two();
    const thief = await new Phone(bank, 'Thief').open();
    const payee = new TouchPayee({card: fromB64u(liya.wallet.cards[0]!.card), signer: await thief.device(),
      verifier: thief.wallet.verifier, server: thief.wallet.server, blocked: thief.wallet.blocked, now: thief.wallet.now},
    ETB(100));
    await expect(payerOf(abebe, link(payee)).meet()).rejects.toMatchObject({code: 'NOT_THEIR_PHONE'});
  });

  it('does not believe a card we did not sign', async () => {
    const {abebe, liya} = await two();
    const fake = await new Bank().card({id: liya.id, name: 'Commercial Bank', key: (await liya.device()).publicKey});
    const w = liya.wallet;
    const payee = new TouchPayee({card: fromB64u(fake.card), signer: await liya.device(), verifier: w.verifier,
      server: w.server, blocked: w.blocked, now: w.now}, ETB(100));
    await expect(payerOf(abebe, link(payee)).meet()).rejects.toMatchObject({code: 'BAD_CARD'});
  });

  it('gives somebody in the middle nothing: swapping keys breaks the signature', async () => {
    const {abebe, liya} = await two();
    const mitm: Wire = async (m, forward) => {
      const hello = decode(m) as {[k: string]: never};
      return forward(encode({...hello, e: openExchange().pub}));
    };
    await expect(payerOf(abebe, link(await payeeOf(liya, ETB(100)), mitm)).meet()).rejects.toMatchObject({code: 'TAMPERED'});
  });

  it('keeps the payee\'s name and the amount off the air', async () => {
    const {abebe, liya} = await two();
    const heard: Uint8Array[] = [];
    const spy: Wire = async (m, forward) => {
      const r = await forward(m);
      heard.push(m, r);
      return r;
    };
    const payer = payerOf(abebe, link(await payeeOf(liya, ETB(77)), spy));
    const offer = await payer.meet();
    await payer.pay(await abebe.wallet.vault.mint(offer.payee.id, birr(77), 'ETB'));
    const air = heard.map(x => Buffer.from(x).toString('latin1')).join('|');
    expect(heard).toHaveLength(4);
    expect(air).not.toContain('Liya');
    expect(air).not.toContain('Abebe');
    expect(air).not.toContain('ETB');
  });

  it('refuses blocked phones, both ways, with no internet', async () => {
    const {bank, abebe, liya} = await two();
    bank.blocked = [kidFor((await liya.device()).publicKey)];
    await abebe.wallet.refresh(true);
    await expect(payerOf(abebe, link(await payeeOf(liya, ETB(10)))).meet()).rejects.toMatchObject({code: 'BLOCKED'});

    const bundle = await abebe.wallet.vault.mint(liya.id, birr(10), 'ETB');
    bank.blocked = [kidFor((await abebe.tee.getOrCreateSigner(offlineAlias(abebe.id))).publicKey)];
    await liya.wallet.refresh(true);
    const problems: string[] = [];
    const payee = await payeeOf(liya, ETB(10), {onProblem: c => problems.push(c)});
    const w = abebe.wallet;
    bank.blocked = [];
    await w.refresh(true); // the payer's own list doesn't mention the payee any more
    const payer = payerOf(abebe, link(payee));
    await payer.meet();
    await expect(payer.pay(bundle)).rejects.toMatchObject({code: 'BLOCKED'});
    expect(problems).toEqual(['BLOCKED']);
  });

  it('refuses a card that is too old, a request that ran out, and your own wallet', async () => {
    const {bank, abebe, liya} = await two();
    const payee = await payeeOf(liya, ETB(10));
    bank.now += 400;
    await expect(payerOf(abebe, link(payee)).meet()).rejects.toMatchObject({code: 'EXPIRED'});
    await expect(payerOf(abebe, link(await payeeOf(abebe, ETB(10)))).meet()).rejects.toMatchObject({code: 'SELF'});
    bank.now += 15 * 86400;
    await expect(payerOf(abebe, link(await payeeOf(liya, ETB(10)))).meet()).rejects.toMatchObject({code: 'CARD_EXPIRED'});
  });

  it('takes one payment per request, for the amount asked, and repeats a lost receipt without counting twice', async () => {
    const {abebe, liya} = await two();
    const got: boolean[] = [];
    const payee = await payeeOf(liya, ETB(50), {onPaid: p => got.push(p.again)});
    const l = link(payee);
    let payer = payerOf(abebe, l);
    const offer = await payer.meet();
    await expect(payer.pay(await abebe.wallet.vault.mint(offer.payee.id, birr(5), 'ETB'))).rejects
      .toMatchObject({code: 'WRONG_AMOUNT'});
    payer = payerOf(abebe, l);
    await payer.meet();
    const bundle = await abebe.wallet.vault.mint(offer.payee.id, birr(50), 'ETB');
    await payer.pay(bundle);
    payer = payerOf(abebe, l); // touched again: same payment, same answer
    await payer.meet();
    await payer.pay(bundle);
    expect(got).toEqual([false, true]);
    payer = payerOf(abebe, l); // a second, different payment on the same request
    await payer.meet();
    await expect(payer.pay(await abebe.wallet.vault.mint(offer.payee.id, birr(50), 'ETB'))).rejects
      .toMatchObject({code: 'EXPIRED'});
    // An old payment shown to a *new* request is recognised, not counted as today's sale.
    const next = await payeeOf(liya, ETB(80), {onPaid: p => got.push(p.again)});
    payer = payerOf(abebe, link(next));
    await payer.meet();
    await payer.pay(bundle);
    expect(got).toEqual([false, true, true]);
  });

  it('will not pay one shop with a payment signed for another', async () => {
    const {bank, abebe, liya} = await two();
    const other = await new Phone(bank, 'Sara').open();
    const payer = payerOf(abebe, link(await payeeOf(other, ETB(10))));
    await payer.meet();
    await expect(payer.pay(await abebe.wallet.vault.mint(liya.id, birr(10), 'ETB'))).rejects
      .toMatchObject({code: 'NOT_FOR_ME'});
  });
});

// ---------------------------------------------------------------- the screens' controllers

class Air implements TouchRadio {
  private payee: ((m: Uint8Array, id: string) => Promise<Uint8Array>) | null = null;
  private seeker: ((l: TouchLink) => void) | null = null;
  /** Lose the reply to message n (1-based) of the next touch: the phones part. */
  dropReply = 0;
  touches = 0;

  async availability() {
    return {nfcAnswer: true, nfcRead: true, bluetooth: true, problem: null};
  }

  async listen(answer: (m: Uint8Array, id: string) => Promise<Uint8Array>) {
    this.payee = answer;
    return () => {
      this.payee = null;
    };
  }

  async seek(onLink: (l: TouchLink) => void) {
    this.seeker = onLink;
    return () => {
      this.seeker = null;
    };
  }

  /** Bring the phones together, over 96-byte packets like a slow NFC chip. */
  touch(): void {
    const responder = new FrameResponder((m, id) => this.payee!(m, id));
    const id = `touch-${++this.touches}`;
    let alive = true;
    let replies = 0;
    const lose = this.dropReply;
    this.dropReply = 0;
    const framed = new FramedLink({id, medium: 'demo', frameSize: 96, get alive() {
      return alive;
    }, close: () => {
      alive = false;
    }, transceive: async f => {
      if (!alive) {
        throw new Error('gone');
      }
      const r = await responder.onFrame(id, f, 96);
      if (r[0] === 0 && ++replies === lose) {
        alive = false;
        throw new Error('gone');
      }
      return r;
    }});
    this.seeker?.(framed);
  }
}

const settle = (): Promise<void> => new Promise(r => setTimeout(r, 40));

const open: TouchPay[] = [];
afterEach(() => open.splice(0).forEach(p => p.close()));

async function screens(o: {load?: number; verified?: boolean; pin?: string; card?: number; known?: boolean} = {}) {
  const bank = new Bank();
  const abebe = await new Phone(bank, 'Abebe').open(o.load ?? birr(1500));
  const liya = await new Phone(bank, 'Liya', {shop: 'Kaldi', verified: o.verified}).open();
  const air = new Air();
  const pin = new LocalPin(abebe.tee, abebe.store, abebe.id);
  if (o.pin) {
    await pin.remember(o.pin);
  }
  const stages: string[] = [];
  const pay = new TouchPay({wallet: abebe.wallet, radio: air, limits: new TouchLimits(abebe.store), localPin: pin,
    known: () => o.known ?? false}, (s: PayStage) => stages.push(s.at));
  open.push(pay);
  const collect = new TouchCollect({wallet: liya.wallet, radio: air, signer: await liya.device()}, () => undefined);
  return {bank, abebe, liya, air, pay, collect, stages, card: liya.wallet.cards[o.card ?? 0]!};
}

describe('touch to pay: one touch', () => {
  it('goes straight through for a small amount to a verified person, after one fingerprint', async () => {
    const {abebe, liya, air, pay, collect, stages, card} = await screens();
    abebe.online = false;
    liya.online = false;
    await collect.start(card, ETB(120));
    await pay.arm();
    air.touch();
    await settle();
    expect(stages).toEqual(['seeking', 'meeting', 'paying', 'paid']);
    expect(collect.stage).toMatchObject({at: 'received', taken: {amount: birr(120), payer: {name: 'Abebe'}}});
    expect(abebe.tee.prompts).toHaveLength(2); // once to load, once to pay
    expect(liya.wallet.queue.size).toBe(1);
    expect(abebe.wallet.vault.sentTokens()[0]!.receipt).toMatchObject({name: 'Liya'});
  });

  it('a phone without a fingerprint sensor: PIN first, then the same single touch', async () => {
    const {abebe, liya, air, pay, collect, stages, card} = await screens({pin: '592847'});
    abebe.tee.enrolled = false;
    abebe.online = false;
    liya.online = false;
    await collect.start(card, ETB(450));
    await expect(pay.arm()).rejects.toMatchObject({code: 'NO_BIOMETRICS'}); // never signs without asking somebody
    await expect(pay.arm(undefined, '110022')).rejects.toMatchObject({code: 'PIN', message: 'Wrong PIN. 4 tries left.'});
    expect(stages).toEqual([]);
    await pay.arm(undefined, '592847');
    air.touch();
    await settle();
    expect(pay.stage).toMatchObject({at: 'asking', need: {pin: false}}); // 450 birr: look at the name, no second PIN
    await pay.approve();
    expect(pay.stage.at).toBe('paid');
    expect(liya.wallet.queue.size).toBe(1);
  });

  it('stops and asks for larger sums, unverified people, or when no amount was set', async () => {
    const big = await screens();
    await big.collect.start(big.card, ETB(350));
    await big.pay.arm();
    big.air.touch();
    await settle();
    expect(big.pay.stage).toMatchObject({at: 'asking', need: {ask: true, pin: false, amount: false}});
    await big.pay.approve();
    expect(big.pay.stage.at).toBe('paid');

    const stranger = await screens({verified: false});
    await stranger.collect.start(stranger.card, ETB(20));
    await stranger.pay.arm();
    stranger.air.touch();
    await settle();
    expect(stranger.pay.stage).toMatchObject({at: 'asking'});

    const open = await screens({card: 1});
    await open.collect.start(open.card, ETB(null));
    await open.pay.arm();
    open.air.touch();
    await settle();
    expect(open.pay.stage).toMatchObject({at: 'asking', need: {amount: true}, offer: {payee: {name: 'Kaldi', kind: 'business'}}});
    await open.pay.approve({amount: birr(45)});
    expect(open.collect.stage).toMatchObject({at: 'received', taken: {amount: birr(45)}});
  });

  it('wants the PIN above 500 birr and after a run of instant payments, checked without internet', async () => {
    const s = await screens({pin: '482915'});
    s.abebe.online = false;
    await s.collect.start(s.card, ETB(700));
    await s.pay.arm();
    s.air.touch();
    await settle();
    expect(s.pay.stage).toMatchObject({at: 'asking', need: {pin: true}});
    await s.pay.approve({pin: '111111'});
    expect(s.pay.stage).toMatchObject({at: 'asking', note: 'Wrong PIN. 4 tries left.'});
    await s.pay.approve({pin: '482915'});
    expect(s.pay.stage.at).toBe('paid');

    const limits = new TouchLimits(new MemoryStore());
    const payee = {verified: true} as Offer['payee'];
    for (let i = 0; i < 5; i++) {
      expect((await limits.needs({amount: birr(10), payee}, true)).ask).toBe(false);
      await limits.paid(birr(10), false);
    }
    expect(await limits.needs({amount: birr(10), payee}, true)).toMatchObject({ask: true, pin: true});
    await limits.paid(birr(10), true);
    expect((await limits.needs({amount: birr(10), payee}, true)).pin).toBe(false);
  });

  it('finishes with a second touch when the phones part before the receipt, and pays once', async () => {
    const s = await screens();
    await s.collect.start(s.card, ETB(90));
    await s.pay.arm();
    s.air.dropReply = 2; // offer arrives, receipt is lost
    s.air.touch();
    await settle();
    expect(s.pay.stage).toMatchObject({at: 'unconfirmed', amount: birr(90)});
    expect(s.collect.stage.at).toBe('received');
    expect(s.abebe.wallet.queue.size).toBe(0); // not handed in by us until they confirm
    s.air.touch();
    await settle();
    expect(s.pay.stage.at).toBe('paid');
    await s.abebe.wallet.sync(true);
    await s.liya.wallet.sync(true);
    expect(s.bank.settled.size).toBe(1);
    expect(s.abebe.wallet.available()).toBe(birr(1410));
  });

  it('never re-sends a payment to a different phone', async () => {
    const s = await screens();
    await s.collect.start(s.card, ETB(90));
    await s.pay.arm();
    s.air.dropReply = 2;
    s.air.touch();
    await settle();
    const sara = await new Phone(s.bank, 'Sara').open();
    const other = new TouchCollect({wallet: sara.wallet, radio: s.air, signer: await sara.device()}, () => undefined);
    await other.start(sara.wallet.cards[0]!, ETB(90));
    s.air.touch();
    await settle();
    expect(s.pay.stage).toMatchObject({at: 'unconfirmed', note: 'That\'s not Liya\'s phone.'});
    expect(other.stage.at).not.toBe('received');
  });

  it('gives up after a minute, needs a real match, and never overspends', async () => {
    jest.useFakeTimers();
    try {
      const s = await screens();
      await s.pay.arm();
      jest.advanceTimersByTime(61_000);
      expect(s.pay.stage).toMatchObject({at: 'ready'});
    } finally {
      jest.useRealTimers();
    }
    const s = await screens({load: birr(100)});
    s.abebe.tee.biometricMatch = false;
    await expect(s.pay.arm()).rejects.toThrow('not recognised');
    s.abebe.tee.biometricMatch = true;
    await s.collect.start(s.card, ETB(120));
    await s.pay.arm();
    s.air.touch();
    await settle();
    expect(s.pay.stage).toMatchObject({at: 'short', amount: birr(120), missing: birr(20)});
    expect(s.abebe.wallet.available()).toBe(birr(100));
  });
});

describe('two QR codes instead of a radio', () => {
  it('carries the same checks', async () => {
    const {abebe, liya, bank} = await two();
    const collect = new TouchCollect({wallet: liya.wallet, radio: null, signer: await liya.device()}, () => undefined);
    const card = liya.wallet.cards[1]!;
    await collect.start(card, ETB(60));
    const code = await collect.offerCode(card, ETB(60));
    expect(code.length).toBeLessThan(900); // still a comfortable QR code
    const w = abebe.wallet;
    const deps = {server: w.server, blocked: w.blocked, now: w.now, me: {ids: [abebe.id], card: fromB64u(w.cards[0]!.card)}};
    const offer = readQrOffer(code, deps);
    expect(offer).toMatchObject({amount: birr(60), payee: {name: 'Kaldi', kind: 'business'}});
    const bundle = await w.vault.mint(offer.payee.id, birr(60), 'ETB');
    const paid = qrPayment(bundle, deps.me.card);
    expect(paid.length).toBeLessThan(1400);
    await collect.scanned(card, ETB(60), paid);
    expect(collect.stage).toMatchObject({at: 'received', taken: {amount: birr(60), payer: {name: 'Abebe'}}});
    bank.now += 3600;
    expect(() => readQrOffer(code, deps)).toThrow('ran out');
    const raw = fromB64u(code.replace('bilyon-offline:o:', ''));
    raw[raw.length - 3] = raw[raw.length - 3]! ^ 1;
    expect(() => readQrOffer(`bilyon-offline:o:${b64u(raw)}`, deps)).toThrow();
    await expect(collect.scanned(card, ETB(60), 'bilyon-offline:p:AAAA')).rejects.toThrow('isn\'t a Bilyon payment');
  });
});

describe('small print', () => {
  it('moves long messages over short packets and notices lost ones', async () => {
    const echo = new FrameResponder(async m => m.slice().reverse());
    const mk = (size: number, mangle?: (f: Uint8Array) => Uint8Array) => new FramedLink({id: 'x', medium: 'ble',
      frameSize: size, alive: true, close: () => undefined,
      transceive: f => echo.onFrame('x', mangle ? mangle(f) : f, size)});
    for (const n of [1, 18, 19, 700, 1200]) {
      const m = Uint8Array.from({length: n}, (_, i) => i & 0xff);
      expect(await mk(20).exchange(m, 1000)).toEqual(m.slice().reverse());
    }
    await expect(mk(20).exchange(new Uint8Array(6000), 1000)).rejects.toThrow('too long');
    await expect(mk(20, f => (f[0] === 1 ? Uint8Array.of(3, f[1]!) : f)).exchange(new Uint8Array(60), 1000)).rejects.toThrow();
    const stuck = new FramedLink({id: 'y', medium: 'nfc', frameSize: 200, alive: true, close: () => undefined,
      transceive: () => new Promise(() => undefined)});
    await expect(stuck.exchange(new Uint8Array(3), 20)).rejects.toThrow('too long');
  });

  it('never lets the clock run backwards, so expired money stays expired', async () => {
    const store = new MemoryStore();
    let ms = 1_000_000_000;
    const c = await Clock.open(store, () => ms);
    await c.sync(2_000_000);
    ms += 7200_000;
    expect(c.now()).toBe(2_007_200);
    ms -= 86_400_000; // someone turns the phone's clock back a day
    expect(c.now()).toBe(2_007_200);
    const again = await Clock.open(store, () => ms);
    expect(again.now()).toBeGreaterThanOrEqual(2_007_200);
  });

  it('locks the offline PIN after five wrong tries until the server has checked it again', async () => {
    const bank = new Bank();
    const p = new LocalPin(bank.tee, new MemoryStore(), 'u1');
    expect(await p.check('482915')).toBe('unset');
    await p.remember('482915');
    expect(await p.check('000000')).toEqual({left: 4});
    expect(await p.check('482915')).toBe('ok');
    for (let i = 0; i < 4; i++) {
      await p.check('000000');
    }
    expect(await p.check('000000')).toBe('locked');
    expect(await p.check('482915')).toBe('locked');
    await p.remember('482915');
    expect(await p.check('482915')).toBe('ok');
  });
});
