import React from 'react';
import {fireEvent, render, screen, waitFor} from '@testing-library/react-native';
import {Text as RNText} from 'react-native';
import {SafeAreaProvider} from 'react-native-safe-area-context';
import {EventStream} from '../src/api/events';
import type {SocketLike} from '../src/gestures/GestureSync';
import {groupDisplay, pressKey, toMinor} from '../src/lib/amountInput';
import {groupDigits, topUpFee} from '../src/lib/bank';
import {dateLabel, dayLabel, greeting, groupByDay, kindMeta, payerIcon, relativeTime, stamp, txTitle} from '../src/lib/format';
import {receiptLines} from '../src/lib/receipt';
import {Avatar, avatarColor, Button, initials, Pill, ProgressBar} from '../src/ui/components';
import {AskProvider, useAsk} from '../src/ui/Ask';
import {CrashBoundary} from '../src/ui/CrashScreen';
import {Icon, ICON_NAMES} from '../src/ui/Icon';
import {QRCode} from '../src/ui/QRCode';
import {makeTheme, ThemeProvider} from '../src/ui/theme';

describe('amount keypad reducer', () => {
  const type = (keys: string[], ccy = 'USD') => keys.reduce((a, k) => pressKey(a, k as never, ccy), '0');

  it('handles digits, decimals and backspace per currency', () => {
    expect(type(['1', '2', '.', '5', '0', '7'])).toBe('12.50'); // third decimal ignored
    expect(type(['0', '0', '7'])).toBe('7'); // no leading zeros
    expect(type(['.', '5'])).toBe('0.5');
    expect(type(['1', '.', '.', '2'])).toBe('1.2');
    expect(type(['5', 'back', 'back'])).toBe('0');
    expect(type(['1', '.', '5'], 'JPY')).toBe('15'); // JPY has no minor unit
    expect(type(Array(12).fill('9'))).toBe('999999999');
  });

  it('converts to minor units exactly and groups for display', () => {
    expect(toMinor('12.5', 'USD')).toBe(1250);
    expect(toMinor('0.1', 'USD') + toMinor('0.2', 'USD')).toBe(30);
    expect(toMinor('12.', 'USD')).toBe(1200);
    expect(toMinor('1500', 'JPY')).toBe(1500);
    expect(groupDisplay('1234567.5')).toBe('1,234,567.5');
    expect(groupDisplay('1000.')).toBe('1,000.');
  });
});

describe('formatting', () => {
  const now = new Date(2026, 10, 26, 15, 0);
  it('labels days and relative times', () => {
    expect(dayLabel(new Date(2026, 10, 26, 9).toISOString(), now)).toBe('Today');
    expect(dayLabel(new Date(2026, 10, 25, 23).toISOString(), now)).toBe('Yesterday');
    expect(dayLabel(new Date(2026, 9, 3).toISOString(), now)).toBe('3 Oct');
    expect(dayLabel(new Date(2025, 0, 9).toISOString(), now)).toBe('9 Jan 2025');
    expect(relativeTime(new Date(now.getTime() - 30_000).toISOString(), now.getTime())).toBe('just now');
    expect(relativeTime(new Date(now.getTime() - 5 * 60_000).toISOString(), now.getTime())).toBe('5 min ago');
    expect(greeting(new Date(2026, 1, 1, 8))).toBe('Good morning');
    expect(greeting(new Date(2026, 1, 1, 20))).toBe('Good evening');
  });

  it('groups history by day and titles rows by counterparty', () => {
    const items = [
      {created_at: new Date(2026, 10, 26, 10).toISOString(), id: 1},
      {created_at: new Date(2026, 10, 26, 8).toISOString(), id: 2},
      {created_at: new Date(2026, 10, 24, 8).toISOString(), id: 3},
    ];
    expect(groupByDay(items, now).map(s => [s.title, s.data.length])).toEqual([['Today', 2], ['24 Nov', 1]]);
    expect(txTitle({kind: 'P2P', direction: 'out', counterparty: {handle: 'bob', display_name: 'Bob'}})).toBe('Bob');
    expect(txTitle({kind: 'DEPOSIT', direction: 'in', counterparty: null})).toBe('Added money');
    expect(kindMeta('SOMETHING_NEW').label).toBe('Something new');
  });
});

class FakeSocket implements SocketLike {
  readyState = 1;
  onopen: SocketLike['onopen'] = null;
  onmessage: SocketLike['onmessage'] = null;
  onclose: SocketLike['onclose'] = null;
  onerror: SocketLike['onerror'] = null;
  constructor(public url: string) {}
  send() {}
  close() {}
  recv(m: object) {
    this.onmessage?.({data: JSON.stringify(m)});
  }
}

describe('dates and payers', () => {
  it('writes dates one way: relative while fresh, whole on a receipt', () => {
    const now = new Date('2026-12-25T17:00:00');
    expect(dateLabel('2026-12-30T08:00:00', now)).toBe('30 Dec');
    expect(dateLabel('2027-01-01T17:10:00', now)).toBe('1 Jan 2027');
    expect(dayLabel('2026-12-24T23:59:00', now)).toBe('Yesterday');
    expect(stamp('2026-12-05T07:04:00')).toBe('5 Dec 2026, 07:04');
  });
  it('shows how somebody without a Bilyon name paid', () => {
    const p = (method: string, customer: unknown = null) => payerIcon({customer, method, status: 'succeeded'});
    expect([p('telebirr'), p('mpesa'), p('card'), p('bilyon'), p('bilyon', {name: 'Liya'})])
      .toEqual(['phone', 'phone', 'card', 'clock', undefined]);
  });
});

describe('when a screen breaks', () => {
  it('says the money is safe, and starts the screen over', () => {
    let broken = true;
    const seen: string[] = [];
    const Fragile = (): React.JSX.Element => {
      if (broken) {
        throw new Error('boom');
      }
      return <RNText>Home</RNText>;
    };
    const quiet = jest.spyOn(console, 'error').mockImplementation(() => undefined);
    render(<CrashBoundary onCrash={e => seen.push(e.message)}><Fragile /></CrashBoundary>);
    expect(screen.getByText(/Your money is safe/)).toBeTruthy();
    expect(seen).toEqual(['boom']);
    broken = false;
    fireEvent.press(screen.getByLabelText('Start again'));
    expect(screen.getByText('Home')).toBeTruthy();
    quiet.mockRestore();
  });
});

describe('money in and out', () => {
  it('works out the card fee like the server does: up to a whole birr', () => {
    expect([topUpFee(101_000, 250), topUpFee(100_000, 250), topUpFee(1_000, 250), topUpFee(50_000, 0)]).toEqual([2_600, 2_500, 100, 0]);
  });
  it('groups account numbers without letting them break over a line', () => {
    expect(groupDigits('1000 1234-56789')).toBe('1000\u00A01234\u00A05678\u00A09');
    expect(groupDigits('')).toBe('');
  });
  it('puts only what is known on a receipt', () => {
    const tx = {entry_id: 'abcdef12-0000', kind: 'P2P', created_at: '2026-12-25T10:05:00', progress: 'done' as const,
      counterparty: {handle: 'liya', display_name: 'Liya Mekonnen'}, meta: {memo: 'Lunch'},
      legs: [{account_kind: 'USER_WALLET', amount: -12_000, currency: 'ETB'}]};
    const lines = receiptLines(tx);
    expect(lines.map(l => l[0])).toEqual(['To', 'Bilyon name', 'Note', 'Date', 'Type', 'Number']);
    expect(lines[1]).toEqual(['Bilyon name', '@liya']);
    expect(receiptLines({...tx, kind: 'MERCHANT_PAYMENT', meta: {ref_id: 'R-77', title: 'Coffee'},
      counterparty: {handle: '817978', display_name: 'Kaldi\'s Coffee', merchant: true}}))
      .toEqual(expect.arrayContaining([['Till', '817978'], ['For', 'Coffee'], ['Number', 'R-77']]));
  });
});

describe('EventStream', () => {
  it('emits resync on hello, forwards events, reconnects with backoff and stops cleanly', () => {
    const sockets: FakeSocket[] = [];
    const timers: {fn: () => void; ms: number}[] = [];
    const s = new EventStream({baseWsUrl: 'ws://x', ticket: 't k', random: () => 0.5,
      socketFactory: u => {
        const f = new FakeSocket(u);
        sockets.push(f);
        return f;
      },
      setTimer: (fn, ms) => timers.push({fn, ms}), clearTimer: () => undefined});
    const got: string[] = [];
    s.subscribe(e => got.push(e.event));
    s.start();
    expect(sockets[0]!.url).toBe('ws://x/v1/ws/events?ticket=t%20k');
    sockets[0]!.recv({type: 'hello'});
    sockets[0]!.recv({type: 'event', event: 'balance.updated', data: {balance: 5}, ts: 1});
    expect(got).toEqual(['resync', 'balance.updated']);
    expect(s.status).toBe('open');
    sockets[0]!.onclose?.({code: 1006});
    sockets.at(-1); // reconnect scheduled
    expect(timers.map(t => t.ms)).toEqual([375]);
    timers[0]!.fn();
    sockets[1]!.onclose?.({code: 1006});
    expect(timers.map(t => t.ms)).toEqual([375, 750]);
    s.stop();
    expect(s.status).toBe('closed');
    sockets[1]!.onclose?.({code: 4403});
    expect(timers).toHaveLength(2);
  });
});

describe('design system', () => {
  it.each([['light', false], ['dark', true]] as const)('every text colour is readable on what it sits on (%s)', (_n, isDark) => {
    const {c} = makeTheme(isDark);
    const lum = (hex: string): number => {
      const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
        .map(v => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)) as [number, number, number];
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const contrast = (a: string, b: string): number => {
      const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x) as [number, number];
      return (hi + 0.05) / (lo + 0.05);
    };
    const pairs: [string, string][] = [
      ...[c.text, c.textMuted, c.accent, c.danger, c.warning, c.success, c.info].map(x => [x, c.bg] as [string, string]),
      ...[c.text, c.textMuted, c.textFaint].map(x => [x, c.surfaceAlt] as [string, string]),
      [c.onPrimary, c.primary], [c.onPrimary, c.primaryPressed], [c.success, c.successSoft], [c.danger, c.dangerSoft],
      [c.warning, c.warningSoft], [c.info, c.infoSoft], [c.accent, c.accentSoft], [c.onHero, c.hero], [c.onHeroMuted, c.hero],
      [c.onHero, c.heroRaised], [c.onHeroMuted, c.heroRaised]];
    expect(pairs.filter(([a, b]) => contrast(a, b) < 4.5).map(([a, b]) => `${a} on ${b}: ${contrast(a, b).toFixed(2)}`)).toEqual([]);
  });

  it('renders icons, avatars, pills, buttons, progress and a scannable QR', () => {
    render(
      <ThemeProvider initial="dark">
        {ICON_NAMES.map(n => <Icon key={n} name={n} />)}
        <Avatar name="Alice Wanjiru" />
        <Pill label="Verified" tone="success" icon="check" />
        <Button title="Pay" onPress={() => undefined} loading />
        <ProgressBar value={1.7} />
        <QRCode value="bilyon://pay/@alice" />
      </ThemeProvider>,
    );
    expect(screen.getByLabelText('avatar Alice Wanjiru')).toBeTruthy();
    expect(screen.getByLabelText('Pay').props.accessibilityState).toMatchObject({busy: true, disabled: true});
    expect(screen.getByLabelText('QR code for bilyon://pay/@alice')).toBeTruthy();
    expect(initials('@alice_wanjiru')).toBe('AW');
    expect(avatarColor('bob')).toBe(avatarColor('bob'));
  });
});

describe('phone + PIN helpers', () => {
  const {formatPhone, groupNational, nationalDigits} = jest.requireActual('../src/auth/deviceStore');
  const {weakPinReason} = jest.requireActual('../src/screens/auth/CreatePinScreen');

  it('normalises Ethiopian numbers as you type', () => {
    expect(nationalDigits('0911 234 567')).toBe('911234567');
    expect(nationalDigits('+251 911234567')).toBe('911234567');
    expect(nationalDigits('9112345678999')).toBe('911234567');
    expect(groupNational('911234567')).toBe('91 123 4567');
    expect(groupNational('9112')).toBe('91 12');
    expect(formatPhone('+251911234567')).toBe('+251 91 123 4567');
    expect(formatPhone('+254712345678')).toBe('+254712345678');
  });

  it('mirrors the server PIN rules', () => {
    expect(weakPinReason('111111', '')).toMatch(/repeat/);
    expect(weakPinReason('123456', '')).toMatch(/sequence/);
    expect(weakPinReason('987654', '')).toMatch(/sequence/);
    expect(weakPinReason('345679', '+251911345679')).toMatch(/phone/);
    expect(weakPinReason('123123', '')).toMatch(/common/);
    expect(weakPinReason('592847', '+251911234567')).toBeNull();
  });
});

describe('asking before something that is hard to undo', () => {
  it('answers yes only when yes was pressed', async () => {
    const answers: boolean[] = [];
    const Asker = (): React.JSX.Element => {
      const ask = useAsk();
      return <Button title="Sign out" onPress={() => void ask({title: 'Sign out?', yes: 'Yes, sign out'}).then(a => answers.push(a))} />;
    };
    render(
      <SafeAreaProvider initialMetrics={{frame: {x: 0, y: 0, width: 390, height: 844}, insets: {top: 0, left: 0, right: 0, bottom: 0}}}>
        <ThemeProvider initial="light"><AskProvider><Asker /></AskProvider></ThemeProvider>
      </SafeAreaProvider>);
    fireEvent.press(screen.getByText('Sign out'));
    fireEvent.press(await screen.findByTestId('ask-no'));
    await waitFor(() => expect(answers).toEqual([false]));
    fireEvent.press(screen.getByText('Sign out'));
    fireEvent.press(await screen.findByTestId('ask-yes'));
    await waitFor(() => expect(answers).toEqual([false, true]));
  });
});
