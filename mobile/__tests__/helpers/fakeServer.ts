/** A stand-in server for the screen tests. Its answers are checked against the app's types, and e2e.backend.test.ts
 *  checks the real server against the same types, so the two can't drift apart. */
import {BilyonApi, Me} from '../../src/api/client';
import {watched} from './contract';

export const NOW = new Date().toISOString();
export const PHONE = '+251911234567';
export const PIN = '592847';
const later = (min: number): string => new Date(Date.now() + min * 60_000).toISOString();
export const SHOP = {id: 'm1', name: 'Abebe Coffee', short_code: '482913', category: 'food', verified: true};

export interface Call {
  method: string;
  path: string;
  body: Record<string, unknown>;
  headers: Record<string, string>;
}

export interface World {
  /** The account asks for a PIN on every payment (what everybody who joins with a number starts with). */
  confirms?: boolean;
  exists?: boolean;
  kycLevel?: number;
  slowBill?: boolean;
  agent?: boolean;
  offline?: boolean;
  /** An online test system: no SMS, no code on the screen. */
  online?: boolean;
}

const payment = (o: object): Record<string, unknown> => ({id: 'p1', tx_ref: 'bg-1', ref_id: 'BLX7Q2', status: 'succeeded', amount: 4500,
  capture: 'automatic', authorized_amount: null, capture_before: null, method: 'bilyon', payer: null, shares: [],
  currency: 'ETB', fee: 0, net: 4500, amount_refunded: 0, refundable: 0, channel: 'buy_goods', customer: null, title: '', description: '',
  metadata: {}, failure_reason: null, merchant: SHOP, created_at: NOW, paid_at: NOW, expires_at: later(30), checkout_url: '',
  deep_link: '', entry_id: 'e10', ...o});

class Refusal {
  constructor(readonly status: number, readonly code: string, readonly message: string, readonly detail: Record<string, unknown> = {}) {}
}

export function fakeServer(calls: Call[] = [], w: World = {}): BilyonApi {
  const user: Me['user'] = {id: 'u1', handle: 'alem', display_name: 'Alem Wondimu', has_pin: true, always_confirm: w.confirms !== false,
    phone: PHONE, is_agent: !!w.agent} as Me['user'];
  const bills: Record<string, unknown>[] = [];
  let kycPending: number | null = null;
  let topUp: Record<string, unknown> = {};

  function answer(c: Call): [number, unknown] {
    const route = c.path.split('?')[0] ?? '';
    const key = `${c.method} ${route}`;
    const confirm = (intent: Record<string, unknown>): void => {
      if (w.confirms !== false && !c.headers['X-Step-Up-Token']) {
        throw new Refusal(401, 'STEP_UP_REQUIRED', 'Confirm', {intent, intent_hash: 'h', methods: ['pin'], need: 'any'});
      }
    };
    const session = {user: {id: 'u1', handle: 'alem', display_name: 'Alem Wondimu', phone: PHONE}, session_token: 't2',
      device: {id: 'd1', device_id: 'dev'}};
    switch (key) {
      case 'GET /v1/time':
        return [200, {server_ms: Date.now(), test_system: !!w.online}];
      case 'POST /v1/auth/phone/start':
        return [200, {otp_id: 'o1', phone: PHONE, masked_phone: '+251 •••• 4567', expires_in: 300, resend_after: 30,
          ...(w.online ? {test_code: true} : {dev_code: '246810'})}];
      case 'POST /v1/auth/phone/verify':
        return [200, {ticket: 'tk', phone: PHONE, purpose: 'sign_in', account_exists: !!w.exists,
          user: w.exists ? {display_name: 'Alem Wondimu', handle: 'alem'} : null}];
      case 'POST /v1/auth/phone/register':
        return [201, session];
      case 'POST /v1/auth/device/status':
        return [200, {frozen: false, biometrics: false, pin_reset_elsewhere: null, new_phone: null}];
      case 'POST /v1/auth/phone/enroll':
      case 'POST /v1/auth/pin/login':
        if (c.body.pin !== PIN) {
          throw new Refusal(401, 'PIN_INVALID', 'Wrong PIN', {attempts_remaining: 4});
        }
        return [200, session];
      case 'POST /v1/auth/step-up/pin':
        if (c.body.pin !== PIN) {
          throw new Refusal(401, 'PIN_INVALID', 'Wrong PIN', {attempts_remaining: 2});
        }
        return [200, {step_up_token: 'su1'}];
      case 'GET /v1/me':
        return [200, {user, accounts: [{id: 'a1', kind: 'USER_WALLET', currency: 'ETB', balance: 1_234_56, minor_units: 2},
          {id: 'a2', kind: 'USER_WALLET', currency: 'USD', balance: 50_00, minor_units: 2},
          {id: 'a3', kind: 'OFFLINE_RESERVE', currency: 'ETB', balance: 200_00, minor_units: 2}]}];
      case 'GET /v1/transactions':
        return [200, {next_cursor: null, items: [
          {id: 2, entry_id: 'e2', kind: 'P2P', account_kind: 'USER_WALLET', amount: -5_00, currency: 'ETB', direction: 'out',
            counterparty: {handle: 'biruk', display_name: 'Biruk Otieno'}, created_at: NOW, meta: {memo: 'coffee'}},
          {id: 1, entry_id: 'e1', kind: 'DEPOSIT', account_kind: 'USER_WALLET', amount: 100_00, currency: 'ETB', direction: 'in',
            counterparty: null, created_at: NOW, meta: {}}]}];
      case 'GET /v1/requests':
        return [200, {items: c.path.includes('incoming') ? [{id: 'r1', direction: 'incoming', amount: 15_00, currency: 'ETB', memo: 'Lunch',
          status: 'PENDING', created_at: NOW, expires_at: later(60), entry_id: null,
          counterparty: {handle: 'chaltu', display_name: 'Chaltu Bekele'}}] : []}];
      case 'GET /v1/contacts/recent':
        return [200, {items: [{handle: 'biruk', display_name: 'Biruk Otieno', last_interaction: NOW}]}];
      case 'POST /try/order':
        return [201, {intent_id: '7c94e728-bc95-4691-8e7c-e1733c517ee1', item: 'Macchiato', amount: 35_00, currency: 'ETB'}];
      case 'GET /v1/miniapps/intents/7c94e728-bc95-4691-8e7c-e1733c517ee1':
        return [200, {id: '7c94e728-bc95-4691-8e7c-e1733c517ee1', app_name: 'Kaldi\'s Coffee', amount: 35_00, currency: 'ETB',
          memo: 'Macchiato', status: 'PENDING', expires_at: later(10)}];
      case 'POST /v1/miniapps/intents/7c94e728-bc95-4691-8e7c-e1733c517ee1/approve':
        confirm({type: 'miniapp', amount: 35_00, currency: 'ETB'});
        return [200, {id: '7c94e728-bc95-4691-8e7c-e1733c517ee1', status: 'APPROVED'}];
      case 'POST /v1/realtime/ticket':
        return [200, {ticket: `ticket-${calls.length}`, expires_in: 30}];
      case 'POST /v1/gestures':
        return [201, {id: 'g1', state: 'CREATED', ws_path: '/v1/ws/gestures/g1', confirm: {intent: {type: 'gesture', session_id: 'g1',
          amount: c.body.amount, currency: 'ETB'}, intent_hash: 'h', methods: ['pin'], need: 'any'}}];
      case 'GET /v1/gestures/incoming':
        return [200, {items: []}];
      case 'POST /v1/gestures/g2/decline':
        return [200, {declined: true}];
      case 'GET /v1/directory/biruk':
        return [200, {user_id: 'u2', handle: 'biruk', display_name: 'Biruk Otieno', verified: true, device_keys: [], passkeys: [], social: []}];
      case 'GET /v1/directory/chaltu':
        return [200, {user_id: 'u3', handle: 'chaltu', display_name: 'Chaltu Bekele', device_keys: [], passkeys: [], social: []}];
      case 'POST /v1/directory/phone':
        return [200, {found: false, phone: c.body.phone, person: null}];
      case 'POST /v1/links':
        confirm({type: 'link', amount: c.body.amount, currency: 'ETB'});
        return [201, {id: 'l1', expires_at: later(10_000)}];
      case 'POST /v1/sandbox/deposits':
        return [201, {balance: 1_734_56}];
      case 'GET /v1/me/top-ups':
        return [200, {minimum: 10_00, maximum: 5_000_00, left_today: 8_000_00, recent: [], ways: [
          {code: 'telebirr', name: 'telebirr', hint: 'You\'ll finish on telebirr\'s own page', needs_phone: false, own_number: true, fee_bps: 0,
            test: true, locked: null},
          {code: 'mpesa', name: 'M-PESA', hint: 'We\'ll send a request to your phone', needs_phone: true, own_number: false, fee_bps: 0,
            test: true, locked: null},
          {code: 'card', name: 'Card', hint: 'Visa or Mastercard', needs_phone: false, own_number: false, fee_bps: 250, test: true,
            locked: 'Check your ID first, then you can use a card'}]}];
      case 'POST /v1/me/top-ups':
        topUp = {id: 't1', method: c.body.method, name: 'telebirr', status: 'waiting', amount: c.body.amount, fee: 0, total: c.body.amount,
          currency: 'ETB', action: {type: 'redirect', url: 'https://telebirr.example/pay'}, reason: null, entry_id: null, created_at: NOW};
        return [201, topUp];
      case 'GET /v1/me/top-ups/t1':
        return [200, {...topUp, status: 'paid', action: null, entry_id: 'e11'}];
      case 'GET /v1/bank-transfers':
        return [200, {fee: 5_00, minimum: 10_00, recent: [], items: [], banks: [
          {code: 'telebirr', name: 'telebirr', kind: 'wallet', label: 'Phone number'},
          {code: 'cbe', name: 'Commercial Bank of Ethiopia', kind: 'bank', label: 'Account number'}]}];
      case 'POST /v1/bank-transfers/lookup':
        return [200, {bank: 'cbe', bank_name: 'Commercial Bank of Ethiopia', account_number: '1000123456789', account_name: 'Hiwot Tadesse',
          fee: 5_00}];
      case 'POST /v1/bank-transfers':
        confirm({type: 'bank_transfer', amount: c.body.amount, currency: 'ETB'});
        return [201, {id: 'bt1', number: 'BT-7QK2M4XA', bank: 'cbe', bank_name: 'Commercial Bank of Ethiopia', account_last4: '6789',
          account_name: 'Hiwot Tadesse', amount: c.body.amount, fee: 5_00, currency: 'ETB', note: c.body.note, status: 'on_the_way',
          reason: null, entry_id: 'e12', created_at: NOW, finished_at: null}];
      case 'POST /v1/transfers':
        confirm({type: 'transfer', amount: c.body.amount, currency: 'ETB'});
        return [201, {entry_id: 'e9', to: 'biruk'}];
      case 'GET /v1/merchants/lookup/482913':
        return [200, SHOP];
      case 'POST /v1/pay/merchant':
        confirm({type: 'buy_goods', amount: c.body.amount, currency: 'ETB'});
        return [200, payment({amount: c.body.amount, net: c.body.amount, title: c.body.reference})];
      case 'GET /v1/pay/prompts':
        return [200, {items: []}];
      case 'GET /v1/businesses':
        return [200, {items: [{id: 'm1', name: 'Abebe Coffee', short_code: '482913', role: 'owner', role_label: 'Owner', verified: false,
          can: ['accept', 'refund']}]}];
      case 'GET /v1/businesses/m1/check':
        return [200, {verified: false, name: 'Abebe Coffee', status: null, legal_name: '', tax_id: '', licence_number: '', reason: null,
          submitted_at: null}];
      case 'POST /v1/businesses/m1/check':
        return [201, {verified: false, name: 'Abebe Coffee', status: 'pending', legal_name: c.body.legal_name, tax_id: c.body.tax_id,
          licence_number: c.body.licence_number, reason: null, submitted_at: NOW}];
      case 'GET /v1/merchants/me':
        return [200, {merchant: {...SHOP, fee_bps: 150, status: 'ACTIVE', created_at: NOW, qr_payload: 'bilyon://pay/merchant/482913'},
          currency: 'ETB', balances: [{currency: 'ETB', balance: 985_00}], today: {count: 3, volume: 1_000_00, fees: 15_00},
          last_7_days: [0, 1, 2, 3, 4, 5, 6].map(i => ({date: `2026-12-0${i + 1}`, volume: i * 1000, count: i})), refunded_7d: 0,
          customers_7d: 2, pending: 0, to_charge: 0, lists_to_approve: 0}];
      case 'GET /v1/payments':
        return [200, {next_before: null, items: [payment({id: 'p9', ref_id: 'BLAAA111', amount: 500_00, fee: 7_50, net: 492_50,
          refundable: 500_00, channel: 'touch', customer: {handle: 'meron', name: 'Meron Tesfaye', phone: PHONE}, title: 'Coffee'})]}];
      case 'GET /v1/billers':
        return [200, {items: [{code: 'eeu_prepaid', name: 'Electricity, prepaid', category: 'electricity', kind: 'prepaid',
          account_label: 'Meter number', min_amount: 20_00, max_amount: 5_000_00, presets: [50_00, 100_00], currency: 'ETB'}]}];
      case 'GET /v1/bills/saved':
      case 'GET /v1/bills':
        return [200, {items: []}];
      case 'POST /v1/bills/lookup':
        return [200, {biller: 'eeu_prepaid', account_number: '12345678901', account_name: 'Abebe Kebede'}];
      case 'POST /v1/bills': {
        confirm({type: 'bill', amount: c.body.amount, currency: 'ETB'});
        const done = {id: 'b1', biller: 'eeu_prepaid', biller_name: 'Electricity, prepaid', category: 'electricity',
          account_number: '12345678901', account_name: 'Abebe Kebede', amount: c.body.amount, currency: 'ETB', status: 'succeeded',
          receipt_no: 'EEU0000012345', token: '1234 5678 9012 3456 7890', units: '47.6 kWh', created_at: NOW};
        return w.slowBill ? [202, {...done, status: 'pending', receipt_no: '', token: null, units: null}] : [201, done];
      }
      case 'GET /v1/notifications':
        return [200, {unread: 1, next_before: null, items: [{id: 'n1', kind: 'bill.paid', title: 'You paid Electricity 100.00 birr',
          body: 'Receipt EEU1', data: {}, read: false, created_at: NOW}]}];
      case 'POST /v1/notifications/read':
        return [200, {marked: 1}];
      case 'POST /v1/me/kyc':
        kycPending = Number(c.body.level);
        return [201, kyc()];
      case 'GET /v1/me/kyc':
        return [200, kyc()];
      case 'GET /v1/cashout':
        return [200, {items: [], fee_rules: {bps: 100, min: 2_00, max: 50_00}}];
      case 'POST /v1/cashout':
        confirm({type: 'cash_out', amount: c.body.amount, fee: 10_00, currency: 'ETB'});
        return [201, cash({code: '482019'})];
      case 'POST /v1/cashout/w1/cancel':
        return [200, cash({status: 'cancelled'})];
      case 'GET /v1/agent/me':
        return [200, {id: 'ag1', code: '1234567', name: 'Bole Mobile Shop', location: 'Bole', status: 'active', float: 8_000_00, currency: 'ETB',
          today: {cash_in: 0, cash_out: 0, commission: 0, count: 0}, commission_total: 0, recent: []}];
      case 'POST /v1/agent/cashout':
        if (c.body.code !== '482019') {
          throw new Refusal(400, 'WRONG_CODE', 'Wrong code. 4 tries left.');
        }
        return [200, {...cash({status: 'redeemed', closed_at: NOW}), customer: 'Meron Tesfaye', give_cash: 1_000_00}];
      case 'GET /v1/me/payments':
        return [200, {reasons: [{code: 'not_received', label: 'It never arrived'}, {code: 'duplicate', label: 'Charged more than once'}],
          items: [{id: 'mp1', ref_id: 'BLX7Q2', merchant: 'Abebe Coffee', title: 'Beans 1kg', amount: 45_00, amount_refunded: 0,
            currency: 'ETB', paid_at: NOW, disputable: true, dispute: null}]}];
      case 'POST /v1/me/disputes':
        return [201, dispute('needs_response')];
      case 'GET /v1/me/disputes/d1':
        return [200, dispute('needs_response')];
      case 'POST /v1/me/disputes/d1/withdraw':
        return [200, dispute('withdrawn')];
      case 'GET /v1/split/bills':
        return [200, {items: bills}];
      case 'POST /v1/split/bills': {
        const people = (c.body.people as {handle: string}[]).map(p => ({request_id: 'rq1', handle: p.handle, name: 'Biruk Otieno',
          amount: Number(c.body.total_amount) / 2, status: 'waiting'}));
        const asked = people.reduce((a, p) => a + p.amount, 0);
        const bill = {id: 'sb1', total_amount: c.body.total_amount, currency: 'ETB', memo: c.body.memo, created_at: NOW, asked, collected: 0,
          own_share: Number(c.body.total_amount) - asked, settled: false, can_remind_at: null, people};
        bills.push(bill);
        return [201, bill];
      }
      case 'GET /v1/split/bills/sb1':
        return [200, bills[0]];
      default:
        throw new Refusal(404, 'NOT_FOUND', `The fake server has no ${key}`);
    }
  }

  const kyc = (): unknown => {
    const lvl = w.kycLevel ?? 0;
    const names = ['Basic', 'Verified', 'Full'];
    return {level: lvl, level_name: names[lvl], limits: {single: 5_000_00, daily: 10_000_00}, frozen: false,
      levels: [0, 1, 2].map(l => ({level: l, name: names[l], single: 5_000_00 * (l + 1), daily: 10_000_00 * (l + 1), requires: ['x']})),
      pending: kycPending ? {id: 'k1', level: kycPending, submitted_at: NOW} : null, last_decision: null};
  };
  const cash = (o: object): object => ({id: 'w1', amount: 1_000_00, fee: 10_00, total: 1_010_00, currency: 'ETB', status: 'active',
    expires_at: later(30), code: null, agent: null, created_at: NOW, closed_at: null, ...o});
  const dispute = (status: string): object => ({id: 'd1', number: 'DP-7KQ2MX4R', status, amount: 45_00, currency: 'ETB', reason: 'not_received',
    reason_label: 'It never arrived', customer_note: 'Nothing arrived at all', merchant_response: null, respond_by: NOW, responded_at: null,
    resolution_note: null, created_at: NOW, resolved_at: null,
    payment: {id: 'mp1', ref_id: 'BLX7Q2', amount: 45_00, title: 'Beans 1kg', paid_at: NOW}, merchant: {name: 'Abebe Coffee', short_code: '482913'}});

  return watched(new BilyonApi('http://test', async (url, init) => {
    if (w.offline) {
      throw new TypeError('Network request failed');
    }
    const call: Call = {method: init.method, path: url.replace('http://test', ''), body: init.body ? JSON.parse(init.body) : {},
      headers: init.headers};
    calls.push(call);
    let status: number;
    let body: unknown;
    try {
      [status, body] = answer(call);
    } catch (e) {
      if (!(e instanceof Refusal)) {
        throw e;
      }
      status = e.status;
      body = {error: {code: e.code, message: e.message, detail: e.detail}};
    }
    return {status, json: async () => body, text: async () => JSON.stringify(body)};
  }, async () => undefined));
}
