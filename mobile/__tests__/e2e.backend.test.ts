/**
 * @jest-environment node
 *
 * End-to-end: the app's own code (signed requests, offline vault, touch protocol, sockets) against a running server.
 * Skipped unless BILYON_E2E_URL is set:
 *
 *   BILYON_E2E_URL=http://127.0.0.1:8000 npx jest e2e --runInBand
 */
import {BilyonApi} from '../src/api/client';
import {EventStream, UserEvent as LiveEvent} from '../src/api/events';
import {DeviceAuth} from '../src/auth/deviceAuth';
import {config} from '../src/config';
import {GestureState, GestureSync} from '../src/gestures/GestureSync';
import {FlickDetector} from '../src/gestures/flick';
import {checkSealKey, sealForServer} from '../src/guest/seal';
import {fromB64u, uuidv4} from '../src/lib/bytes';
import {formatMinor} from '../src/lib/money';
import {receiptLines} from '../src/lib/receipt';
import {MemoryStore} from '../src/offline/types';
import {OfflineWallet} from '../src/offline/wallet';
import {approachProfile, flickProfile, SensorSimulator} from '../src/simulator/SensorSimulator';
import {TeeSimulator} from '../src/simulator/TeeSimulator';
import {TouchPayee, TouchPayer} from '../src/touch/protocol';
import {takeMisfits} from './helpers/contract';
import {BASE, CODE, join, nodeFetch, NodeWS, Person, PIN, unique, waitFor} from './helpers/live';

const d = BASE ? describe : describe.skip;
jest.setTimeout(60_000);
const birr = (n: number): number => n * 100;

d('the app against a live server', () => {
  afterEach(() => {
    expect(takeMisfits()).toEqual([]); // every answer had the fields the app's types promise
  });

  it('phone, code and PIN; a stolen session token is useless; a wrong clock corrects itself', async () => {
    const liya = await join('liya', {birr: 10});
    expect((await liya.api.me()).user.has_pin).toBe(true);

    // A thief with the token but another phone.
    const thief = new BilyonApi(BASE, nodeFetch);
    thief.token = liya.api.token;
    await expect(thief.me()).rejects.toMatchObject({code: 'PROOF_REQUIRED'});
    thief.signer = new DeviceAuth(new TeeSimulator('x'), liya.phone);
    await expect(thief.me()).rejects.toMatchObject({code: 'PROOF_INVALID'});

    // The same phone, two hours behind.
    const late = new BilyonApi(BASE, nodeFetch);
    late.signer = new DeviceAuth(liya.tee, liya.phone, () => Date.now() - 7_200_000);
    await late.pinLogin({phone: liya.phone, device_id: liya.deviceId, pin: PIN});
    expect((await late.me()).user.handle).toBe(liya.handle);
    await expect(late.pinLogin({phone: liya.phone, device_id: liya.deviceId, pin: '110022'})).rejects
      .toMatchObject({code: 'PIN_INVALID'});

    // Sign out everywhere ends both sessions at once.
    await liya.api.logout(true);
    await expect(late.me()).rejects.toMatchObject({status: 401});
  });

  it('fingerprint sign-in and confirmation; freezing stops money from leaving', async () => {
    const a = await join('abel', {birr: 9_000});
    const b = await join('bekele');
    const key = await a.auth.newBioKey(a.session.user.id);
    await a.api.withStepUp(a.pin, t => a.api.enableBiometrics(key, t));
    const s = await a.api.bioLogin(a.auth, a.phone, a.deviceId);
    expect(s.user.id).toBe(a.session.user.id);

    const byFinger = async (intent: Record<string, unknown>, _m: string[], ask?: {hash: string}) =>
      a.api.bioStepUp(a.auth, intent, ask?.hash ?? '', 'Pay');
    const k = uuidv4();
    await a.api.withStepUp(byFinger, t => a.api.transfer({to_handle: b.handle, amount: birr(700), currency: 'ETB'}, k, t));
    expect(await b.etb()).toBe(birr(700));

    // Above the strong limit a fingerprint alone is not enough: the PIN is added to the same confirmation.
    const k2 = uuidv4();
    let need = '';
    await a.api.withStepUp(async (intent, m, ask) => {
      need = ask?.need ?? '';
      const first = await byFinger(intent, m, ask);
      return a.api.pinStepUp(intent, PIN, first);
    }, t => a.api.transfer({to_handle: b.handle, amount: birr(4_000), currency: 'ETB'}, k2, t)).catch(e => {
      expect(e.code).toMatch(/LIMIT|KYC/); // level 0 accounts stop earlier; the confirmation itself was accepted
    });
    expect(['any', 'all']).toContain(need);

    await a.api.freeze();
    const back = new BilyonApi(BASE, nodeFetch);
    back.signer = a.auth;
    await back.pinLogin({phone: a.phone, device_id: a.deviceId, pin: PIN});
    const k3 = uuidv4();
    await expect(back.withStepUp(i => back.pinStepUp(i, PIN), t => back.transfer({to_handle: b.handle, amount: birr(1),
      currency: 'ETB'}, k3, t))).rejects.toMatchObject({code: 'ACCOUNT_FROZEN'});
  });

  it('touch to pay with no internet on either side, settled exactly once afterwards', async () => {
    const a = await join('abebe', {birr: 1_000});
    const b = await join('selam');
    const wallet = (p: Person): Promise<OfflineWallet> => OfflineWallet.open({api: p.api, keys: p.tee, store: new MemoryStore(),
      userId: p.session.user.id});
    const wa = await wallet(a);
    const wb = await wallet(b);
    await wa.load(birr(500), 'ETB', 'Test phone', a.pin);
    expect(await a.etb()).toBe(birr(500));

    // --- no server calls from here ...
    const got: number[] = [];
    const payee = new TouchPayee({card: fromB64u(wb.cards[0]!.card), signer: await b.auth.signer(), verifier: wb.verifier,
      server: wb.server, blocked: wb.blocked, now: wb.now}, {amount: birr(120), currency: 'ETB', reference: 'Coffee'},
    {onPaid: t => got.push(t.amount)});
    const payer = new TouchPayer({server: wa.server, blocked: wa.blocked, now: wa.now,
      me: {ids: [a.session.user.id], card: fromB64u(wa.cards[0]!.card)}},
    {id: 'l', medium: 'demo', alive: true, close: () => undefined, exchange: m => payee.answer(m, 'l')});
    const offer = await payer.meet();
    expect(offer).toMatchObject({amount: birr(120), reference: 'Coffee', payee: {name: 'selam Test'}});
    const bundle = await wa.vault.mint(offer.payee.id, birr(120), 'ETB', {session: offer.sessionId});
    expect((await payer.pay(bundle)).signature).toHaveLength(86);
    expect(got).toEqual([birr(120)]);
    // --- ... to here

    await wb.keep(bundle, 'payee');
    await wb.sync(true);
    await wa.keep(bundle, 'payer'); // the payer handing in the same token changes nothing
    await wa.sync(true);
    expect(await b.etb()).toBe(birr(120));
    expect(wa.available()).toBe(birr(380));
  });

  it('pays on the shop\'s phone with an SMS code and a PIN the shop never sees', async () => {
    const [shop, meron] = [await join('shop'), await join('meron', {birr: 2_000})];
    await meron.api.withStepUp(meron.pin, t => meron.api.guestPayOn({pin: '705316', per_payment: birr(500), per_day: birr(1_000)}, t));
    const {merchant} = await shop.api.createMerchant('Bole Books', 'retail');
    // Only shops whose licence we have seen may do this.
    await expect(shop.api.guestStart({phone: meron.phone, amount: birr(200), currency: 'ETB', business: merchant.id}))
      .rejects.toMatchObject({code: 'BUSINESS_NOT_VERIFIED'});

    const till = process.env.BILYON_E2E_TILL; // a checked shop, for example the demo's Kaldi's Coffee
    if (!till) {
      return;
    }
    const wallet = await OfflineWallet.open({api: shop.api, keys: shop.tee, store: new MemoryStore(), userId: shop.session.user.id});
    const g = await shop.api.guestStart({phone: meron.phone, amount: birr(200), currency: 'ETB', till});
    const {dev_code} = await shop.api.guestCode(g.id);
    const key = checkSealKey(g.seal_key, g.seal_cert, wallet.server);
    const done = await shop.api.guestConfirm(g.id, sealForServer({pin: '705316', code: dev_code ?? CODE}, key, g.id));
    expect(done.status).toBe('paid');
    expect(await meron.etb()).toBe(birr(1_800));
    expect((await meron.api.guestPay()).recent?.[0]).toMatchObject({amount: birr(200)});
    await waitFor(async () => (await meron.api.notifications()).items.some(n => n.title === 'Paid on another phone'));
  });

  it('splits a bill, reminds, and shows who has paid', async () => {
    const [kal, abi, sara] = [await join('kal'), await join('abi', {birr: 500}), await join('sara')];
    const k = uuidv4();
    const bill = await kal.api.splitBill({total_amount: birr(900), currency: 'ETB', memo: 'Lunch', include_me: true,
      people: [{handle: abi.handle}, {handle: sara.handle, amount: birr(200)}]}, k);
    expect(bill.people.map(p => p.amount)).toEqual([birr(350), birr(200)]);
    expect((await kal.api.splitBill({total_amount: birr(900), currency: 'ETB', memo: 'Lunch', include_me: true,
      people: [{handle: abi.handle}, {handle: sara.handle, amount: birr(200)}]}, k)).id).toBe(bill.id);
    const [r] = (await abi.api.requests('incoming', 'PENDING')).items;
    const pk = uuidv4();
    const none = abi.api.payRequest(r!.id, pk);
    await expect(none).rejects.toMatchObject({code: 'STEP_UP_REQUIRED'});
    await abi.api.withStepUp(abi.pin, t => abi.api.payRequest(r!.id, pk, t));
    await kal.api.remindSplitBill(bill.id);
    await waitFor(async () => (await sara.api.notifications()).items.some(n => n.kind === 'request.reminder'));
    const now = await kal.api.getSplitBill(bill.id);
    expect(now).toMatchObject({collected: birr(350), asked: birr(550), settled: false});
    expect((await kal.api.splitBills())[0]?.id).toBe(bill.id);
  });

  it('live events, requests, history and contacts', async () => {
    const [a, b] = [await join('ana'), await join('biruk', {birr: 200})];
    const got: LiveEvent[] = [];
    const stream = new EventStream({baseWsUrl: a.api.wsBase, ticket: () => a.api.socketTicket(),
      socketFactory: url => new NodeWS(url)});
    stream.subscribe(e => got.push(e));
    stream.start();
    await waitFor(() => got.some(e => e.event === 'resync'));
    const req = await a.api.createRequest({from_handle: b.handle, amount: birr(15), currency: 'ETB', memo: 'lunch'});
    const key = uuidv4();
    const paid = await b.api.withStepUp(b.pin, t => b.api.payRequest(req.id, key, t));
    expect(paid.status).toBe('PAID');
    expect((await b.api.payRequest(req.id, key)).entry_id).toBe(paid.entry_id); // a retry is not a second payment
    await waitFor(() => got.some(e => e.event === 'request.updated' && e.data.status === 'PAID') &&
      got.some(e => e.event === 'balance.updated'));
    stream.stop();
    expect((await b.api.history({limit: 5, direction: 'out'})).items[0]).toMatchObject({kind: 'REQUEST_PAYMENT',
      amount: -birr(15), counterparty: {handle: a.handle}});
    expect((await b.api.recentContacts()).items[0]?.handle).toBe(a.handle);
    expect(await b.etb()).toBe(birr(185));
  });

  it('flick: aim, throw and catch over two real sockets', async () => {
    const [a, b] = [await join('flo', {birr: 100}), await join('gigi')];
    const g = await a.api.createGesture('FLICK', birr(25), 'ETB', b.handle);
    const step = await a.api.confirmed(a.pin, g.confirm);
    const mk = (p: Person, seen: GestureState[]): GestureSync => new GestureSync({baseWsUrl: p.api.wsBase,
      sessionId: g.id, ticket: () => p.api.socketTicket(), socketFactory: url => new NodeWS(url)},
    {onState: e => seen.push(e.state)});
    const seen: GestureState[] = [];
    const thrower = mk(a, seen);
    const receiver = mk(b, []);
    thrower.connect();
    receiver.connect();
    await waitFor(() => thrower.role === 'thrower' && receiver.role === 'receiver');
    const sim = new SensorSimulator();
    const det = new FlickDetector({
      onLock: l => thrower.transition('LOCKED', {distance_m: l.distanceM, azimuth_deg: l.azimuthDeg, source: 'uwb'}),
      onFlick: e => thrower.transition('FLICKED', {velocity: e.velocity, speed: e.vForward, step_up_token: step}),
    });
    sim.uwbBus.subscribe(f => det.onUwb(f));
    sim.motionBus.subscribe(m => det.onMotion(m));
    sim.injectUwb(approachProfile({t0: 0, peerId: b.handle, fromM: 1.4, toM: 1.4, ms: 300}));
    await waitFor(() => thrower.state === 'LOCKED');
    sim.injectMotion(flickProfile({t0: 300, peakSpeed: 3}));
    await waitFor(() => receiver.state === 'IN_FLIGHT');
    receiver.transition('CAUGHT');
    await waitFor(() => thrower.state === 'CAUGHT' && receiver.state === 'CAUGHT');
    expect(seen).toEqual(['LOCKED', 'FLICKED', 'IN_FLIGHT', 'CAUGHT']);
    thrower.close();
    receiver.close();
    expect(await b.etb()).toBe(birr(25));
  });

  it('a shop: till code, push to phone, refund, bank payout, dispute', async () => {
    const [shop, buyer] = [await join('coffee'), await join('buyer', {birr: 3_000})];
    const till = (await shop.api.createMerchant('E2E Coffee', 'food')).merchant.short_code;
    expect((await buyer.api.lookupMerchant(till)).name).toBe('E2E Coffee');
    const k1 = uuidv4();
    const sale = await buyer.api.withStepUp(buyer.pin, t => buyer.api.buyGoods({short_code: till, amount: 4_500, currency: 'ETB',
      reference: 'Table 4'}, k1, t));
    expect(sale.status).toBe('succeeded');
    const co = await shop.api.createCheckout({amount: birr(100), currency: 'ETB', title: 'Beans'});
    await shop.api.pushCheckout(co.tx_ref, buyer.phone);
    expect((await buyer.api.paymentPrompts()).items.map(p => p.id)).toContain(co.id);
    const k2 = uuidv4();
    await buyer.api.withStepUp(buyer.pin, t => buyer.api.confirmCheckout(co.id, k2, t));
    expect(await shop.api.verifyCheckout(co.tx_ref)).toMatchObject({status: 'succeeded', fee: 150, net: 9_850});
    const dash = await shop.api.merchantDashboard();
    expect(dash.balances[0]?.balance).toBe(4_500 - 68 + 9_850);
    await shop.api.refund(co.tx_ref, 2_000, 'Out of beans');

    const k3 = uuidv4();
    await buyer.api.withStepUp(buyer.pin, t => buyer.api.buyGoods({short_code: till, amount: birr(200), currency: 'ETB'}, k3, t));
    const {items, reasons} = await buyer.api.myMerchantPayments();
    const open = await buyer.api.openDispute({payment_id: items[0]!.id, reason: reasons[0]!.code, note: 'The cake never arrived'});
    expect(open.status).toBe('needs_response');
    const lost = await shop.api.request<{status: string}>('POST', `/v1/disputes/${open.id}/accept`);
    expect(lost.status).toBe('lost');
    expect((await buyer.api.dispute(open.id)).status).toBe('lost');

    const acct = await shop.api.request<{account_name: string; id: string}>('POST', '/v1/bank_accounts', {bank: 'cbe',
      account_number: '1000123456789'});
    expect(acct.account_name).toBeTruthy();
    expect((await shop.api.businesses()).items[0]).toMatchObject({role: 'owner', verified: false});
    expect((await shop.api.businessCheck((await shop.api.businesses()).items[0]!.id)).status).toBeNull();
  });

  it('a shop sets money aside, charges part of it, and pays its staff with one approval', async () => {
    const guest = await join('guest', {birr: 5_000});
    const hotel = await join('hotel');
    const cook = await join('cook');
    await hotel.api.createMerchant('Hotel Test', 'services');
    const room = await hotel.api.createCheckout({amount: birr(4_000), currency: 'ETB', title: 'Room 12', capture: 'manual'});
    const k = uuidv4();
    const held = await guest.api.withStepUp(guest.pin, t => guest.api.confirmCheckout(room.id, k, t));
    expect(held.status).toBe('authorized');
    expect(await guest.etb()).toBe(birr(1_000));
    const charged = await hotel.api.charge(room.tx_ref, birr(3_000));
    expect(charged).toMatchObject({status: 'succeeded', amount: birr(3_000), authorized_amount: birr(4_000)});
    expect(await guest.etb()).toBe(birr(2_000));

    let list = await hotel.api.prepareBulkPayout('Wages', [{name: 'Cook Test', phone_number: cook.phone, amount: birr(1_200)},
      {name: 'Somebody Else', bank: 'cbe', account_number: '1000123456789', amount: birr(300)}]);
    await waitFor(async () => (list = await hotel.api.bulkPayout(list.id)).status === 'ready');
    expect((await hotel.api.merchantDashboard()).lists_to_approve).toBe(1);
    expect(list).toMatchObject({count: 2, problems: 0, different: 1});
    const total = list.amount + list.fees;
    const approve = (accept: boolean, amount = total) => hotel.api.withStepUp(hotel.pin, t => hotel.api.approveBulkPayout(list.id,
      {amount, count: 2, accept_different_names: accept}, t));
    await expect(approve(false)).rejects.toMatchObject({code: 'NAMES_DIFFERENT'});
    await expect(approve(true, total - 1)).rejects.toMatchObject({code: 'BULK_PAYOUT_CHANGED'});
    await approve(true);
    await waitFor(async () => (await cook.etb()) === birr(1_200));
    expect((await hotel.api.bulkPayouts()).items[0]?.status).toBe('sending'); // the bank hasn't answered yet
    expect((await cook.api.notifications()).items[0]?.title).toBe('Hotel Test paid you 1,200.00 birr');
  });

  it('adds money from M-PESA, and sends some to a bank account it checked by name', async () => {
    const me = await join('inout');
    expect((await me.api.topUps()).ways.map(w => w.code)).toEqual(['telebirr', 'mpesa', 'card']);
    const k = uuidv4();
    const add = await me.api.startTopUp('mpesa', 60_000, '0711223344', k);
    expect(add).toMatchObject({status: 'waiting', amount: 60_000, action: {type: 'phone'}});
    expect((await me.api.startTopUp('mpesa', 60_000, '0711223344', k)).id).toBe(add.id); // the answer got lost: same top-up
    let now = add;
    for (let i = 0; i < 25 && now.status === 'waiting'; i++) {
      await new Promise(r => setTimeout(r, 800));
      now = await me.api.topUp(add.id);
    }
    expect(now.status).toBe('paid');
    const who = await me.api.lookUpAccount('cbe', '1000 1234 56789');
    const body = {bank: 'cbe', account_number: who.account_number, account_name: who.account_name, amount: 25_000, note: 'Rent'};
    const k2 = uuidv4();
    const t = await me.api.withStepUp(me.pin, tok => me.api.sendToBank(body, k2, tok));
    expect(t).toMatchObject({status: 'on_the_way', account_last4: '6789', fee: 500});
    const wallet = (await me.api.me()).accounts.find(a => a.kind === 'USER_WALLET' && a.currency === 'ETB');
    expect(wallet?.balance).toBe(60_000 - 25_500);
    const receipt = await me.api.transaction(t.entry_id);
    expect(receipt).toMatchObject({progress: 'on_the_way', counterparty: {display_name: who.account_name}});
    expect(receiptLines(receipt)).toEqual(expect.arrayContaining([['Bank', 'Commercial Bank of Ethiopia, ending 6789'],
      ['Fee', formatMinor(500, 'ETB')], ['Note', 'Rent'], ['Number', t.number]]));
    const k3 = uuidv4();
    await expect(me.api.withStepUp(me.pin, tok => me.api.sendToBank({...body, account_name: 'Somebody Else'}, k3, tok)))
      .rejects.toMatchObject({code: 'NAME_CHANGED'});
  }, 40_000);

  it('bills, invoices, subscriptions, statements and cash', async () => {
    const [shop, buyer] = [await join('gym'), await join('member', {birr: 3_000})];
    await shop.api.createMerchant('E2E Gym', 'services');
    const due = new Date(Date.now() + 7 * 86400_000).toISOString().slice(0, 10);
    const inv = await shop.api.request<{id: string; total: number}>('POST', '/v1/invoices', {customer_name: 'Member',
      customer_phone: buyer.phone, currency: 'ETB', due_date: due, send: true,
      items: [{description: 'Personal training', quantity: 2, unit_amount: 20_000}]});
    const co = await buyer.api.checkoutForInvoice(inv.id);
    const k1 = uuidv4();
    await buyer.api.withStepUp(buyer.pin, t => buyer.api.confirmCheckout(co.id, k1, t));
    expect((await buyer.api.invoice(inv.id)).status).toBe('paid');
    const link = await shop.api.request<{slug: string}>('POST', '/v1/payment_links', {title: 'Donation', currency: 'ETB', min_amount: 1_000});
    const lc = await buyer.api.checkoutForLink(link.slug, 5_000);
    const k2 = uuidv4();
    await buyer.api.withStepUp(buyer.pin, t => buyer.api.confirmCheckout(lc.id, k2, t));
    const plan = await shop.api.request<{id: string}>('POST', '/v1/plans', {name: 'Monthly', amount: 60_000, currency: 'ETB'});
    expect((await buyer.api.withStepUp(buyer.pin, t => buyer.api.subscribe(plan.id, t))).status).toBe('active');

    const k3 = uuidv4();
    const bill = await buyer.api.withStepUp(buyer.pin, t => buyer.api.payBill({biller: 'eeu_prepaid', account_number: '12345678901',
      amount: 10_000}, k3, t));
    expect(bill.token?.replace(/ /g, '')).toHaveLength(20);
    const k4 = uuidv4();
    const slow = await buyer.api.withStepUp(buyer.pin, t => buyer.api.payBill({biller: 'eeu_prepaid', account_number: '12345678888',
      amount: 10_000}, k4, t));
    expect(slow).toMatchObject({status: 'pending', token: null}); // held, not lost

    const rules = (await buyer.api.cashouts()).fee_rules;
    expect(rules).toEqual({bps: 100, min: 200, max: 5_000});
    const k5 = uuidv4();
    const cash = await buyer.api.withStepUp(buyer.pin, t => buyer.api.createCashout(50_000, k5, t));
    expect(cash.code).toMatch(/^\d{6}$/);
    expect((await buyer.api.cancelCashout(cash.id)).status).toBe('cancelled');
    expect(await buyer.etb()).toBe(300_000 - 40_000 - 5_000 - 60_000 - 20_000);
    const {url} = await buyer.api.statementLink(new Date().toISOString().slice(0, 7), 'ETB', 'csv');
    const csv = await (await nodeFetch(url, {method: 'GET', headers: {}})).text();
    expect(csv.trim().split('\n').pop()).toContain('1,750.00');
  });

  it('every other screen gets the data its types promise', async () => {
    const [a, b] = [await join('nat', {birr: 1_000}), await join('oli')];
    const invite = uuidv4();
    await a.api.withStepUp(a.pin, t => a.api.sendToPhone('+251911777000', birr(5), 'ETB', 'hi', invite, t));
    const link = await a.api.withStepUp(a.pin, t => a.api.createLink(birr(7), 'ETB', 3600, 'gift', 'link-key-1', t));
    await a.api.linkPreview(link.id);
    const q = await a.api.quote({sell_currency: 'ETB', buy_currency: 'USD', sell_amount: birr(100)});
    const k = uuidv4();
    await a.api.withStepUp(a.pin, t => a.api.executeQuote(q.id, k, t));
    const k2 = uuidv4();
    const sent = await a.api.withStepUp(a.pin, t => a.api.transfer({to_handle: b.handle, amount: 100, currency: 'ETB', memo: 'x'}, k2, t));
    await a.api.transaction(sent.entry_id);
    for (const name of ['sessions', 'trustedDevices', 'transactions', 'devices', 'offlineBootstrap', 'limits', 'securityEvents',
      'passkeysList', 'requests', 'paymentPrompts', 'businesses', 'guestPay', 'billers', 'bills', 'savedBillers', 'myDisputes',
      'myMerchantPayments', 'cashouts', 'notifications', 'kyc', 'splitBills', 'mySubscriptions', 'myInvoices'] as const) {
      await (a.api as unknown as Record<string, () => Promise<unknown>>)[name]!();
    }
    await a.api.resolve(b.handle);
    await a.api.lookupPhone(b.phone);
    await a.api.billLookup('eeu_prepaid', '12345678901');
    await a.api.deviceStatus(a.phone, a.deviceId);
    await a.api.markNotificationsRead();
    await a.api.updateProfile('Nat Test');
    await a.api.createMerchant('Contract Shop', 'retail');
    for (const name of ['merchantDashboard', 'merchantPayments', 'apiKeys', 'webhooks', 'deliveries'] as const) {
      await (a.api as unknown as Record<string, () => Promise<unknown>>)[name]!();
    }
    await a.api.createApiKeys();
  });

  it('passkeys still open an account without a phone number', async () => {
    const tee = new TeeSimulator(config.simulatorOrigin);
    const api = new BilyonApi(BASE, nodeFetch);
    const handle = unique('pk');
    const s = await api.register(handle, handle, tee.passkeys());
    const again = new BilyonApi(BASE, nodeFetch);
    expect((await again.login(handle, tee.passkeys())).user.id).toBe(s.user.id);
    await api.deposit('USD', 200_000);
    const k = uuidv4();
    tee.biometricMatch = false;
    const other = await join('pkfriend');
    await expect(api.withStepUp(tee.passkeys(), t => api.transfer({to_handle: other.handle, amount: 75_000, currency: 'USD'}, k, t)))
      .rejects.toBeTruthy();
  });
});
