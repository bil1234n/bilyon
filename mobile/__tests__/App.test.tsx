import '@testing-library/react-native/extend-expect';
import {act, fireEvent, render, screen, waitFor, within} from '@testing-library/react-native';
import {Linking} from 'react-native';
import React from 'react';
import App from '../src/App';
import {MemoryStore} from '../src/offline/types';
import {takeMisfits} from './helpers/contract';
import {Call, fakeServer, PHONE, PIN, World} from './helpers/fakeServer';

jest.mock('react-native-safe-area-context', () => {
  const inset = {top: 0, right: 0, bottom: 0, left: 0};
  return {
    SafeAreaProvider: ({children}: {children: React.ReactNode}) => children,
    SafeAreaView: ({children}: {children: React.ReactNode}) => children,
    SafeAreaInsetsContext: {Consumer: ({children}: {children: (i: typeof inset) => React.ReactNode}) => children(inset)},
    useSafeAreaInsets: () => inset,
    useSafeAreaFrame: () => ({x: 0, y: 0, width: 390, height: 844}),
    initialWindowMetrics: {insets: inset, frame: {x: 0, y: 0, width: 390, height: 844}},
  };
});

jest.setTimeout(20_000);
const Br = (s: string): string => `Br\u00A0${s}`;
const OWNER = {phone: PHONE, device_id: 'dev', user_id: 'u1', display_name: 'Alem Wondimu', handle: 'alem', biometrics: false};
const tap = (label: string): void => {
  fireEvent.press(screen.getByLabelText(label));
};
const tapWhenThere = async (label: string): Promise<void> => {
  fireEvent.press(await screen.findByLabelText(label));
};
const type = (label: string, text: string): void => {
  fireEvent.changeText(screen.getByLabelText(label), text);
};
async function digits(s: string): Promise<void> {
  for (const d of s) {
    fireEvent.press(await screen.findByLabelText(`Digit ${d}`));
  }
}
/** The amount keypad (its keys are plain numbers; the PIN pad says "Digit 5"). */
async function amount(s: string): Promise<void> {
  for (const d of s) {
    fireEvent.press(await screen.findByLabelText(d === '.' ? 'Decimal point' : d));
  }
}
const posted = (calls: Call[], path: string): Call[] => calls.filter(c => c.method === 'POST' && c.path === path);

function start(kv: MemoryStore, w: World = {}, calls: Call[] = [], startUnlocked = false, live = false): Call[] {
  render(<App overrides={{kv, api: fakeServer(calls, w), disableLive: !live, startUnlocked}} />);
  return calls;
}

/** The server's end of a live connection, played by the test. */
class Line {
  static all: Line[] = [];
  static to(path: string): Line {
    const found = [...Line.all].reverse().find(l => l.url.includes(path));
    if (!found) {
      throw new Error(`Nobody called ${path}`);
    }
    return found;
  }
  readyState = 1;
  heard: {type: string; state?: string; payload?: Record<string, unknown>}[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: {data: string}) => void) | null = null;
  onclose: ((e: {code: number}) => void) | null = null;
  constructor(readonly url: string) {
    Line.all.push(this);
  }
  send(data: string): void {
    this.heard.push(JSON.parse(data));
  }
  close(): void {
    this.readyState = 3;
  }
  say(msg: object): void {
    act(() => this.onmessage?.({data: JSON.stringify(msg)}));
  }
  state(state: string, seq: number, payload: object = {}): void {
    this.say({type: 'state', state, seq, by: 'server', payload, server_ts: 0});
  }
}

async function signedIn(w: World = {}, live = false): Promise<Call[]> {
  const kv = new MemoryStore();
  await kv.setItem('bilyon.pin_device', JSON.stringify(OWNER));
  await kv.setItem('bilyon.session', JSON.stringify({user: {id: 'u1', handle: 'alem', display_name: 'Alem Wondimu'}, session_token: 't',
    account: PHONE}));
  await kv.setItem('bilyon.bio_asked', '1');
  const calls = start(kv, w, [], true, live);
  await waitFor(() => expect(screen.getByTestId('hero-balance')).toHaveTextContent(Br('1,234.56')));
  return calls;
}

afterEach(() => {
  expect(takeMisfits()).toEqual([]);
});

describe('getting in', () => {
  it('an online test system says what it is, and asks for its test code', async () => {
    start(new MemoryStore(), {online: true});
    expect(await screen.findByText('Test system')).toBeTruthy();
    await digits('911234567');
    fireEvent.press(screen.getByTestId('phone-continue'));
    expect(await screen.findByText(/no SMS was sent/)).toBeTruthy();
    expect(screen.queryByLabelText('Use sandbox code')).toBeNull(); // the code is never on the screen
  });

  it('new number: SMS code, name, PIN twice, home', async () => {
    const kv = new MemoryStore();
    const calls = start(kv);
    await digits('911234567');
    fireEvent.press(screen.getByTestId('phone-continue'));
    expect(await screen.findByText('Enter the code')).toBeTruthy();
    tap('Use sandbox code');
    fireEvent.changeText(await screen.findByLabelText('Full name'), 'Alem Wondimu');
    fireEvent.press(await screen.findByText('@alem_wondimu'));
    tap('Continue');
    expect(await screen.findByText('Create your PIN')).toBeTruthy();
    await digits('123456');
    expect(await screen.findByText(/sequence/)).toBeTruthy(); // refused on the spot
    await digits(PIN);
    expect(await screen.findByText('Confirm your PIN')).toBeTruthy();
    await digits(PIN);
    await waitFor(() => expect(screen.getByTestId('hero-balance')).toBeTruthy());
    const [reg] = posted(calls, '/v1/auth/phone/register');
    expect(reg!.body).toMatchObject({ticket: 'tk', handle: 'alem_wondimu', display_name: 'Alem Wondimu', pin: PIN, key_level: 'software'});
    expect(reg!.body.device_key).toMatch(/^[A-Za-z0-9_-]{86,88}$/);
    // signed from the very first request about a person (what time it is, anybody may ask)
    expect(calls.filter(c => c.path !== '/v1/time').every(c => c.headers['Bilyon-Proof'])).toBe(true);
    const kept = [...(kv as unknown as {m: Map<string, string>}).m?.values() ?? []].join(' ');
    expect(kept).not.toContain(PIN); // the PIN itself is never stored
  });

  it('this phone knows me: my name and a PIN pad, nothing else', async () => {
    const kv = new MemoryStore();
    await kv.setItem('bilyon.pin_device', JSON.stringify(OWNER));
    start(kv);
    expect(await screen.findByTestId('welcome-name')).toHaveTextContent('Selam, Alem');
    expect(screen.getByText('+251 91 123 4567')).toBeTruthy();
    await digits('110022');
    expect(await screen.findByText('Wrong PIN. 4 tries left.')).toBeTruthy();
    await digits(PIN);
    await waitFor(() => expect(screen.getByTestId('hero-balance')).toBeTruthy());
  });

  it('opens locked, and without internet the chip in the phone checks the PIN', async () => {
    const kv = new MemoryStore();
    await kv.setItem('bilyon.pin_device', JSON.stringify(OWNER));
    const w: World = {};
    start(kv, w);
    await screen.findByTestId('welcome-name');
    await digits(PIN);
    await waitFor(() => expect(screen.getByTestId('hero-balance')).toBeTruthy());
    screen.unmount();
    const off: World = {offline: true};
    start(kv, off);
    expect(await screen.findByTestId('app-lock')).toBeTruthy();
    expect(screen.queryByTestId('hero-balance')).toBeNull(); // nothing private is drawn behind the lock
    await digits('110022');
    expect(await screen.findByText(/Wrong PIN\. \d tries left without internet/)).toBeTruthy();
    await digits(PIN);
    await waitFor(() => expect(screen.getByTestId('hero-balance')).toBeTruthy());
  });
});

describe('home and money', () => {
  it('shows the balance, offline money, who is asking and what happened', async () => {
    await signedIn();
    expect(screen.getByText('Alem')).toBeTruthy();
    expect(screen.getByText(`${Br('200.00')} ready for offline payments`)).toBeTruthy();
    expect(screen.getByText('Chaltu Bekele requested')).toBeTruthy();
    expect(screen.getByText('Biruk Otieno')).toBeTruthy();
    expect(screen.getByText(`-${Br('5.00')}`)).toBeTruthy();
    expect(screen.getByText(`+${Br('100.00')}`)).toBeTruthy();
    tap('USD wallet');
    expect(screen.getByTestId('hero-balance')).toHaveTextContent('$ 50.00');
    tap('Hide balance');
    expect(screen.getByTestId('hero-balance')).toHaveTextContent('••••••');
  });

  it('adds money: how much, from telebirr, and it is there when I come back', async () => {
    const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(true);
    const calls = await signedIn();
    tap('Add money');
    await tapWhenThere('500');
    tap('Continue');
    expect(await screen.findByText(`Add ${Br('500.00')} from`)).toBeTruthy();
    expect(screen.getByText('Check your ID first, then you can use a card')).toBeTruthy();
    fireEvent.press(screen.getByTestId('way-telebirr'));
    expect(await screen.findByText('Finish at telebirr')).toBeTruthy();
    expect(open).toHaveBeenCalledWith('https://telebirr.example/pay');
    expect(await screen.findByText('In your wallet', {}, {timeout: 6000})).toBeTruthy();
    expect(posted(calls, '/v1/me/top-ups')[0]!.body).toMatchObject({method: 'telebirr', amount: 500_00});
    expect(posted(calls, '/v1/me/top-ups')[0]!.headers['Idempotency-Key']).toBeTruthy();
  }, 15_000);

  it('asks for the number when M-PESA is not my own', async () => {
    const calls = await signedIn();
    tap('Add money');
    await tapWhenThere('100');
    tap('Continue');
    fireEvent.press(await screen.findByTestId('way-mpesa'));
    fireEvent.changeText(await screen.findByLabelText('Safaricom number'), '0911223344');
    expect(screen.getByLabelText('Send the request').props.accessibilityState.disabled).toBe(true); // that's not Safaricom
    fireEvent.changeText(screen.getByLabelText('Safaricom number'), '0711223344');
    tap('Send the request');
    await waitFor(() => expect(posted(calls, '/v1/me/top-ups')).toHaveLength(1));
    expect(posted(calls, '/v1/me/top-ups')[0]!.body).toMatchObject({method: 'mpesa', phone_number: '0711223344'});
  });

  it('sends to a bank account: whose it is, how much, PIN, on its way', async () => {
    const calls = await signedIn();
    tap('Cash out');
    fireEvent.press(await screen.findByTestId('out-bank'));
    fireEvent.press(await screen.findByTestId('bank-cbe'));
    fireEvent.changeText(await screen.findByLabelText('Account number'), '1000 1234 56789');
    tap('Continue');
    expect(await screen.findByTestId('bank-name')).toHaveTextContent('Hiwot Tadesse');
    await amount('250');
    tap('Continue');
    expect(await screen.findByText(Br('255.00'))).toBeTruthy(); // what leaves my wallet, fee included
    tap(`Send ${Br('250.00')}`);
    expect(await screen.findByTestId('confirm-amount')).toHaveTextContent(Br('255.00'));
    await digits(PIN);
    expect(await screen.findByText('On its way to Hiwot Tadesse')).toBeTruthy();
    const [first, second] = posted(calls, '/v1/bank-transfers');
    expect(second!.body).toMatchObject({bank: 'cbe', account_number: '1000123456789', account_name: 'Hiwot Tadesse', amount: 250_00});
    expect(first!.headers['Idempotency-Key']).toBe(second!.headers['Idempotency-Key']);
  });

  it('sends to somebody I paid before: amount, note, PIN, done', async () => {
    const calls = await signedIn();
    tap('Send');
    await tapWhenThere('Pay Biruk Otieno');
    await amount('12.5');
    expect(screen.getByTestId('amount-display')).toHaveTextContent('12.5');
    tap('Continue');
    fireEvent.changeText(await screen.findByLabelText('Note (optional)'), 'pizza');
    tap(`Send ${Br('12.50')}`);
    expect(await screen.findByTestId('pin-sheet')).toBeTruthy();
    expect(screen.getByTestId('confirm-amount')).toHaveTextContent(Br('12.50'));
    await digits('000009');
    expect(await screen.findByText('Wrong PIN. 2 tries left.')).toBeTruthy();
    await digits(PIN);
    expect(await screen.findByText('Sent to Biruk Otieno')).toBeTruthy();
    const [first, second] = posted(calls, '/v1/transfers');
    expect(second!.headers['X-Step-Up-Token']).toBe('su1');
    expect(first!.headers['Idempotency-Key']).toBe(second!.headers['Idempotency-Key']);
    expect(second!.body).toMatchObject({to_handle: 'biruk', amount: 12_50, currency: 'ETB', memo: 'pizza'});
  });

  it('sends to a number that has no wallet yet', async () => {
    const calls = await signedIn();
    tap('Send');
    fireEvent.changeText(await screen.findByLabelText('Search handle'), '0912 345 678');
    await tapWhenThere('+251 91 234 5678');
    await amount('50');
    tap('Continue');
    await tapWhenThere(`Send ${Br('50.00')}`);
    await digits(PIN);
    expect(await screen.findByText('Sent to +251 91 234 5678')).toBeTruthy();
    expect(posted(calls, '/v1/links').at(-1)!.body).toMatchObject({to_phone: '+251912345678', amount: 50_00});
  });

  it('splits a bill and shows who is still to pay', async () => {
    const calls = await signedIn();
    tap('Split a bill');
    await amount('800');
    fireEvent.changeText(screen.getByLabelText('What was it for'), 'Lunch');
    tap('Continue');
    await tapWhenThere('Add Biruk Otieno');
    expect(await screen.findAllByText(Br('400.00'))).toHaveLength(2); // mine and his
    tap(`Ask Biruk for ${Br('400')}`);
    expect(await screen.findByTestId('bill-collected')).toHaveTextContent(Br('0.00'));
    expect(screen.getByText('Waiting')).toBeTruthy();
    expect(posted(calls, '/v1/split/bills')[0]!.body).toEqual({total_amount: 800_00, currency: 'ETB', memo: 'Lunch', include_me: true,
      people: [{handle: 'biruk'}]});
  });

  it('cash out: the fee is shown before the code is made', async () => {
    const calls = await signedIn();
    tap('Cash out');
    fireEvent.press(await screen.findByTestId('out-cash'));
    await tapWhenThere('1,000');
    expect(await screen.findByText(`${Br('1,010')} leaves your wallet, with a fee of ${Br('10')}`)).toBeTruthy();
    tap(`Get code for ${Br('1,000')}`);
    expect(await screen.findByTestId('confirm-amount')).toHaveTextContent(Br('1,010.00'));
    await digits(PIN);
    expect(await screen.findByTestId('cashout-code')).toHaveTextContent('482 019');
    expect(screen.getByText(/Expires in \d+:\d\d/)).toBeTruthy();
    const [first, second] = posted(calls, '/v1/cashout');
    expect(first!.headers['Idempotency-Key']).toBe(second!.headers['Idempotency-Key']);
    tap('Cancel code');
    expect(await screen.findByText('Cancelled. The money is back in your wallet.')).toBeTruthy();
  });

  it('activity by day, and the dark theme', async () => {
    await signedIn();
    tap('Activity');
    expect(await screen.findByText('Today')).toBeTruthy();
    expect(await screen.findAllByTestId('activity-row')).toHaveLength(2);
    tap('Profile');
    await tapWhenThere('Dark');
    await act(async () => undefined);
    expect(screen.getByLabelText('Dark').props.accessibilityState.selected).toBe(true);
  });
});

describe('shops and bills', () => {
  it('pays a till number and shows the receipt', async () => {
    const calls = await signedIn();
    tap('Pay a shop');
    fireEvent.changeText(await screen.findByLabelText('Merchant code'), '482913');
    expect(await screen.findByText('Abebe Coffee')).toBeTruthy();
    tap('Continue');
    await amount('45');
    tap('Review');
    fireEvent.changeText(await screen.findByLabelText('Reference'), 'Table 4');
    tap(`Pay ${Br('45.00')}`);
    await screen.findByTestId('pin-sheet');
    await digits(PIN);
    expect(await screen.findByTestId('receipt-amount')).toHaveTextContent(Br('45.00'));
    expect(screen.getByText('BLX7Q2')).toBeTruthy();
    expect(posted(calls, '/v1/pay/merchant').at(-1)!.body).toMatchObject({short_code: '482913', amount: 45_00, reference: 'Table 4'});
  });

  it('scanning a shop\'s code opens it; somebody else\'s QR is explained', async () => {
    await signedIn();
    tap('Scan to pay');
    expect(await screen.findByTestId('scan-camera')).toBeTruthy();
    const scanner = (globalThis as Record<string, unknown>).__codeScanner as {onCodeScanned(codes: {value?: string}[]): void};
    act(() => scanner.onCodeScanned([{value: 'https://evil.example/phish'}]));
    expect(await screen.findByText(/isn't a Bilyon code/)).toBeTruthy();
    act(() => scanner.onCodeScanned([{value: 'bilyon://pay/merchant/482913'}]));
    expect(await screen.findByText('Abebe Coffee')).toBeTruthy();
  });

  it('my shop: balance, till number, a sale and how it was paid', async () => {
    await signedIn();
    tap('More');
    await tapWhenThere('Business');
    expect(await screen.findByTestId('business-balance')).toHaveTextContent(Br('985.00'));
    expect(screen.getByTestId('till-code')).toHaveTextContent('482913');
    fireEvent.press(screen.getByText('Meron Tesfaye'));
    expect(await screen.findByText('Phones touched')).toBeTruthy();
    expect(screen.getByText(Br('492.50'))).toBeTruthy();
    expect(screen.getByLabelText('Refund')).toBeTruthy();
  });

  it('sends the trade licence for the green tick', async () => {
    const calls = await signedIn();
    tap('More');
    await tapWhenThere('Business');
    fireEvent.press(await screen.findByTestId('business-check'));
    fireEvent.changeText(await screen.findByLabelText('Name on the licence'), 'Abebe Kebede PLC');
    type('Tax number (TIN)', '0012345678');
    type('Licence number', 'AA/BO/03/14/6677/2016');
    tap('Take photo');
    await screen.findByText('Ready');
    tap('Send for checking');
    expect(await screen.findByText('We\'re looking at your licence')).toBeTruthy();
    expect(posted(calls, '/v1/businesses/m1/check')[0]!.body).toMatchObject({tax_id: '0012345678'});
  });

  it('prepaid electricity: whose meter, how much, PIN, token', async () => {
    const calls = await signedIn();
    tap('Bills');
    fireEvent.press(await screen.findByTestId('biller-eeu_prepaid'));
    fireEvent.changeText(await screen.findByLabelText('Meter number'), '12345678901');
    tap('Continue');
    expect(await screen.findByText('Abebe Kebede')).toBeTruthy();
    tap(Br('100'));
    tap(`Pay ${Br('100.00')}`);
    await screen.findByTestId('pin-sheet');
    await digits(PIN);
    expect(await screen.findByTestId('bill-token')).toHaveTextContent('1234 5678 9012 3456 7890');
    expect(posted(calls, '/v1/bills').at(-1)!.body).toMatchObject({biller: 'eeu_prepaid', account_number: '12345678901', amount: 100_00});
  });

  it('a biller that answers late: the money is on hold, not lost', async () => {
    await signedIn({slowBill: true});
    tap('Bills');
    fireEvent.press(await screen.findByTestId('biller-eeu_prepaid'));
    fireEvent.changeText(await screen.findByLabelText('Meter number'), '12345678888');
    tap('Continue');
    await tapWhenThere(Br('100'));
    tap(`Pay ${Br('100.00')}`);
    await screen.findByTestId('pin-sheet');
    await digits(PIN);
    expect(await screen.findByTestId('bill-status')).toHaveTextContent(/Processing/);
    expect(screen.getByText(/Your money is on hold, not lost/)).toBeTruthy();
    expect(screen.queryByTestId('bill-token')).toBeNull();
  });

  it('something went wrong with an order: dispute it, then take it back', async () => {
    const calls = await signedIn();
    tap('Your profile');
    fireEvent.press(await screen.findByText('Payments to businesses'));
    fireEvent.press(await screen.findByText('Abebe Coffee'));
    await tapWhenThere('It never arrived');
    type('Dispute details', 'Nothing arrived at all');
    tap('Open dispute');
    expect(await screen.findByText('DP-7KQ2MX4R')).toBeTruthy();
    expect(posted(calls, '/v1/me/disputes')[0]!.body).toEqual({payment_id: 'mp1', reason: 'not_received', note: 'Nothing arrived at all'});
    tap('Withdraw dispute');
    expect(await screen.findByText('Dispute withdrawn')).toBeTruthy();
    expect(screen.queryByLabelText('Withdraw dispute')).toBeNull();
  });

  it('an agent: a wrong code is refused, the right one says how much cash to hand over', async () => {
    await signedIn({agent: true});
    tap('Agent tools');
    expect(await screen.findByTestId('agent-float')).toHaveTextContent(Br('8,000.00'));
    type('Customer phone', '0911223344');
    type('Withdrawal code', '111111');
    tap('Check code');
    expect(await screen.findByText('Wrong code. 4 tries left.')).toBeTruthy();
    type('Withdrawal code', '482019');
    tap('Check code');
    expect(await screen.findByText(`Give ${Br('1,000.00')} cash`)).toBeTruthy();
    expect(screen.getByText('to Meron Tesfaye')).toBeTruthy();
  });
});

describe('account', () => {
  it('the bell, and verifying an ID', async () => {
    const calls = await signedIn();
    tap('Notifications');
    expect(await screen.findByText('You paid Electricity 100.00 birr')).toBeTruthy();
    expect(screen.getByLabelText('unread')).toBeTruthy();
    tap('Back');
    await tapWhenThere('Profile');
    fireEvent.press(await screen.findByText('Verification'));
    expect(await screen.findByTestId('kyc-level')).toHaveTextContent('Level 0, Basic');
    type('Full name on ID', 'Alem Wondimu');
    type('Date of birth', '1992-03-04');
    type('ID number', '123412341234');
    tap('Submit for review');
    expect(await screen.findByText('Level 1 is being reviewed')).toBeTruthy();
    expect(posted(calls, '/v1/me/kyc')[0]!.body).toMatchObject({level: 1, id_type: 'fayda', id_number: '123412341234'});
  });

  it('level 2 needs an address and a photo', async () => {
    const calls = await signedIn({kycLevel: 1});
    tap('Your profile');
    fireEvent.press(await screen.findByText('Verification'));
    fireEvent.changeText(await screen.findByLabelText('Full name on ID'), 'Alem Wondimu');
    type('Date of birth', '1992-03-04');
    type('ID number', '123412341234');
    type('Home address', 'Bole, Woreda 03, House 1120');
    tap('Take photo');
    expect(await screen.findByText('Ready')).toBeTruthy();
    tap('Submit for review');
    expect(await screen.findByText('Level 2 is being reviewed')).toBeTruthy();
    expect(posted(calls, '/v1/me/kyc')[0]!.body).toMatchObject({level: 2, address: 'Bole, Woreda 03, House 1120',
      document_base64: 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB'});
  });
});

describe('a shop inside the app', () => {
  it('orders a coffee: the wallet says who and how much, not the shop', async () => {
    const calls = await signedIn();
    tap('Profile');
    fireEvent.press(await screen.findByText('Mini-apps'));
    expect(await screen.findByText('Sees your @name, nothing else about you')).toBeTruthy();
    fireEvent.press(screen.getByTestId('open-coffee'));
    expect(await screen.findByText('Selam, @alem. What can we get you?')).toBeTruthy();
    tap('Order Macchiato');
    expect(await screen.findByTestId('confirm-amount')).toHaveTextContent(Br('35.00'));
    expect(screen.getByText('Pay Kaldi\'s Coffee')).toBeTruthy();
    await digits(PIN);
    expect(await screen.findByText('Your Macchiato is paid')).toBeTruthy();
    expect(posted(calls, '/try/order')[0]!.body).toEqual({item: 'macchiato'});
  });
});

describe('throwing money across the table', () => {
  const real = globalThis.WebSocket;
  const snapshot = (o: object = {}): object => ({type: 'snapshot', session_id: 'g1', state: 'CREATED', seq: 0, role: 'thrower',
    amount: 25_00, currency: 'ETB', thrower_id: 'u1', receiver_id: 'u2', receiver_here: false, reason: null, missed: [], ...o});
  beforeEach(() => {
    Line.all = [];
    (globalThis as {WebSocket: unknown}).WebSocket = Line;
  });
  afterEach(() => {
    screen.unmount();
    globalThis.WebSocket = real;
  });

  async function toThrow(): Promise<Line> {
    tap('More');
    await tapWhenThere('Flick to send');
    await tapWhenThere('Pay Biruk Otieno');
    await amount('25');
    fireEvent.press(await screen.findByTestId('flick-continue'));
    expect(await screen.findByTestId('confirm-amount')).toHaveTextContent(Br('25.00'));
    await digits(PIN);
    await screen.findByText('Waiting for Biruk');
    await waitFor(() => Line.to('/v1/ws/gestures/g1'));
    const room = Line.to('/v1/ws/gestures/g1');
    room.say(snapshot());
    return room;
  }

  it('confirm once, their phone answers, throw, caught', async () => {
    const calls = await signedIn();
    const room = await toThrow();
    expect(posted(calls, '/v1/gestures')[0]!.body).toMatchObject({kind: 'FLICK', amount: 25_00, receiver_handle: 'biruk'});
    expect(screen.queryByTestId('throw')).toBeNull(); // nothing to throw at yet
    room.say({type: 'peer', event: 'joined', user_id: 'u1'}); // my own other phone doesn't count
    expect(room.heard).toEqual([]);
    room.say({type: 'peer', event: 'joined', user_id: 'u2'});
    expect(room.heard).toEqual([{type: 'transition', state: 'LOCKED', payload: {source: 'named'}}]);
    room.state('LOCKED', 1, {source: 'named'});
    expect(await screen.findByText('Flick your phone at Biruk')).toBeTruthy();
    fireEvent.press(screen.getByTestId('throw'));
    expect(room.heard.at(-1)).toEqual({type: 'transition', state: 'FLICKED', payload: {step_up_token: 'su1'}});
    expect(screen.getByText('On its way')).toBeTruthy();
    expect(screen.queryByTestId('throw')).toBeNull(); // one throw
    room.state('FLICKED', 2);
    room.state('IN_FLIGHT', 3);
    room.state('CAUGHT', 4, {entry_id: 'e1', amount: 25_00, currency: 'ETB'});
    expect(await screen.findByTestId('flick-caught')).toBeTruthy();
    expect(screen.getByText('by Biruk Otieno')).toBeTruthy();
  });

  it('a flick of the phone throws it; a refusal brings the coin back; they can say no', async () => {
    await signedIn();
    const room = await toThrow();
    room.say({type: 'peer', event: 'joined', user_id: 'u2'});
    room.state('LOCKED', 1);
    await screen.findByText('Flick your phone at Biruk');
    room.say({type: 'error', code: 'INSUFFICIENT_FUNDS', message: 'There isn\'t enough in your wallet'});
    expect(await screen.findByText('There isn\'t enough in your wallet')).toBeTruthy();
    expect(screen.getByTestId('throw')).toBeTruthy(); // still here
    room.state('ABORTED', 2, {reason: 'DECLINED'});
    expect(await screen.findByText('Nothing was sent')).toBeTruthy();
    expect(screen.getByText('Biruk said not now.')).toBeTruthy();
    tap('Send it the usual way');
    expect(await screen.findByText('Send money')).toBeTruthy();
  });

  it('leaving before the throw tells the other phone', async () => {
    await signedIn();
    const room = await toThrow();
    tap('Back');
    await waitFor(() => expect(room.heard.at(-1)).toEqual({type: 'transition', state: 'ABORTED', payload: {reason: 'USER_ABORT'}}));
  });

  it('somebody throws me money: it slides up, I catch it, the screen turns yellow', async () => {
    await signedIn({}, true);
    await waitFor(() => Line.to('/v1/ws/events'));
    const live = Line.to('/v1/ws/events');
    live.say({type: 'hello'});
    const offer = {session_id: 'g2', from: 'biruk', name: 'Biruk Otieno', verified: true, amount: 50_00, currency: 'ETB'};
    live.say({type: 'event', event: 'gesture.incoming', data: offer, ts: 1});
    expect(await screen.findByTestId('incoming-amount')).toHaveTextContent(Br('50.00'));
    expect(screen.getByText('Checked by ID')).toBeTruthy();
    fireEvent.press(screen.getByTestId('catch-it'));
    expect(await screen.findByText('Get ready')).toBeTruthy();
    await waitFor(() => Line.to('/v1/ws/gestures/g2'));
    const room = Line.to('/v1/ws/gestures/g2');
    room.say(snapshot({session_id: 'g2', role: 'receiver', thrower_id: 'u2', receiver_id: 'u1', receiver_here: true, amount: 50_00}));
    room.state('LOCKED', 1);
    expect(screen.getByText('Biruk can throw now')).toBeTruthy();
    room.state('FLICKED', 2);
    room.state('IN_FLIGHT', 3);
    expect(screen.getByText('Here it comes')).toBeTruthy();
    await waitFor(() => expect(room.heard.at(-1)).toMatchObject({type: 'transition', state: 'CAUGHT'}), {timeout: 3000});
    expect(screen.queryByTestId('catch-got')).toBeNull(); // yellow only once the server says it's mine
    room.state('CAUGHT', 4, {entry_id: 'e1', amount: 50_00, currency: 'ETB'});
    await waitFor(() => expect(screen.getByTestId('flood')).toBeTruthy());
  });

  it('not now, and an offer that goes away by itself', async () => {
    const calls = await signedIn({}, true);
    await waitFor(() => Line.to('/v1/ws/events'));
    const live = Line.to('/v1/ws/events');
    live.say({type: 'hello'});
    const offer = {session_id: 'g2', from: 'biruk', name: 'Biruk Otieno', verified: false, amount: 50_00, currency: 'ETB'};
    live.say({type: 'event', event: 'gesture.incoming', data: offer, ts: 1});
    await screen.findByTestId('incoming-throw');
    live.say({type: 'event', event: 'gesture.closed', data: {session_id: 'g2'}, ts: 2});
    await waitFor(() => expect(screen.queryByTestId('incoming-throw')).toBeNull());
    live.say({type: 'event', event: 'gesture.incoming', data: offer, ts: 3});
    await screen.findByTestId('incoming-throw');
    fireEvent.press(within(screen.getByTestId('incoming-throw')).getByLabelText('Not now'));
    await waitFor(() => expect(posted(calls, '/v1/gestures/g2/decline')).toHaveLength(1));
    expect(screen.queryByTestId('incoming-throw')).toBeNull();
  });
});
