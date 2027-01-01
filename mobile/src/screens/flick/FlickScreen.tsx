/**
 * Throw money to somebody across the table. Say who and how much, confirm once, and their phone lights up. Then flick
 * yours towards them, or push the coin off the top of the screen, and it lands on theirs. The money moves when it lands.
 */
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {StatusBar, useWindowDimensions, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {config} from '../../config';
import {FlickDetector} from '../../gestures/flick';
import {ProximityDetector} from '../../gestures/proximity';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {firstName} from '../../lib/format';
import {formatMinor, formatShort} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Avatar, Banner, Button, IconButton, Screen, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {Recipient, RecipientPicker} from '../pay/RecipientPicker';
import {useRoom} from './room';
import {ThrowCoin} from './ThrowCoin';

const SLOW_MS = 12_000;
const GIVE_UP_MS = 100_000;

export function FlickScreen({navigation}: MainScreenProps<'Flick'>): React.JSX.Element {
  const {api, me} = useApp();
  const confirm = useConfirm();
  const ccy = config.defaultCurrency;
  const [to, setTo] = useState<Recipient | null>(null);
  const [text, setText] = useState('0');
  const [ready, setReady] = useState<{id: string; token?: string; again(): Promise<string | undefined>} | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const amount = toMinor(text, ccy);
  const balance = me ? me.accounts.find(a => a.kind === 'USER_WALLET' && a.currency === ccy)?.balance ?? 0 : undefined;
  const short = balance !== undefined && amount > balance;

  /** Confirm first, so that the throw itself is instant. */
  async function begin(): Promise<void> {
    if (!to) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const g = await api.createGesture('FLICK', amount, ccy, to.handle);
      const again = (): Promise<string | undefined> => api.confirmed(confirm({title: `Flick to ${to.display_name}`,
        avatar: to.display_name, amount, currency: ccy}), g.confirm);
      setReady({id: g.id, token: await again(), again});
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  if (!to) {
    return (
      <Screen title="Flick to send" subtitle="Who's across from you?" onBack={() => navigation.goBack()}>
        <RecipientPicker onPick={setTo} />
      </Screen>
    );
  }
  if (!ready) {
    return (
      <Screen title={`Flick to ${firstName(to.display_name)}`} onBack={() => setTo(null)} scroll={false} footer={
        <Button title="Continue" onPress={() => void begin()} loading={busy} disabled={!amount || short} testID="flick-continue" />}>
        <View style={{flex: 1, justifyContent: 'center', alignItems: 'center', gap: 6}}>
          <Avatar name={to.display_name} size={56} />
          <AmountDisplay value={text} currency={ccy} />
          <Text variant="callout" tone={short ? 'danger' : 'muted'} center>
            {balance === undefined ? ' ' : short ? `You have ${formatMinor(balance, ccy)}` : `${formatMinor(balance, ccy)} in your wallet`}
          </Text>
          {error ? <Banner tone="danger" title={error} /> : null}
        </View>
        <Keypad currency={ccy} onKey={(k: AmountKey) => setText(v => pressKey(v, k, ccy))} />
      </Screen>
    );
  }
  return <Throw key={ready.id} to={to} amount={amount} currency={ccy} id={ready.id} confirmed={ready.token} confirmAgain={ready.again}
                onClose={() => navigation.goBack()}
                onAgain={() => setReady(null)}
                onUsual={() => navigation.replace('Send', {handle: to.handle, amount})} />;
}

function Throw({to, amount, currency, id, confirmed, confirmAgain, onClose, onAgain, onUsual}: {to: Recipient; amount: number;
  currency: string; id: string; confirmed?: string; confirmAgain(): Promise<string | undefined>; onClose(): void; onAgain(): void;
  onUsual(): void}): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  const {height} = useWindowDimensions();
  const {hardware} = useApp();
  const room = useRoom(id);
  const {state, theyAreHere, send, stop, refused} = room;
  const [token, setToken] = useState(confirmed);
  const [thrown, setThrown] = useState(false);
  const [slow, setSlow] = useState(false);
  const them = firstName(to.display_name);
  const ready = theyAreHere && state === 'LOCKED';
  const flying = thrown || state === 'FLICKED' || state === 'IN_FLIGHT';

  useEffect(() => {
    if (theyAreHere && state === 'CREATED') {
      hardware.haptics.play('lock');
      send('LOCKED', {source: 'named'});
    }
  }, [theyAreHere, state, send, hardware]);

  const fly = useCallback((how: Record<string, unknown> = {}) => {
    hardware.haptics.play('impact');
    setThrown(true);
    send('FLICKED', {...how, ...(token ? {step_up_token: token} : {})});
  }, [hardware, send, token]);
  const again = useRef(confirmAgain);
  again.current = confirmAgain;
  useEffect(() => {
    if (!refused) {
      return;
    }
    setThrown(false); // the coin comes back
    if (refused.code.startsWith('STEP_UP')) { // they took a while to open it, and a confirmation only lasts two minutes
      again.current().then(setToken).catch(() => undefined);
    }
  }, [refused]);
  useEffect(() => {
    if (state === 'CAUGHT') {
      hardware.haptics.play('success');
    }
  }, [state, hardware]);

  // The phone itself is the throwing arm. Where there's a distance chip, holding the phones together drops the coin too.
  const throwing = ready && !thrown;
  const flyRef = useRef(fly);
  flyRef.current = fly;
  useEffect(() => {
    if (!throwing) {
      return;
    }
    let gone = false;
    const once = (how: Record<string, unknown>): void => {
      if (!gone) {
        gone = true;
        flyRef.current(how);
      }
    };
    const flick = new FlickDetector({onFlick: e => once({velocity: e.velocity.map(v => Number(v.toFixed(2))),
      speed: Number(e.vForward.toFixed(2))})});
    flick.aimAt(to.handle);
    const near = new ProximityDetector(ev => {
      if (ev.type === 'near') {
        setTimeout(() => near.isNear(ev.peerId) && once({}), 600);
      }
    }, hardware.haptics);
    const off = [hardware.motion.subscribe(s => flick.onMotion(s)), hardware.uwb.subscribe(f => near.onUwb(f)),
      hardware.nfc.subscribe(e => near.onNfc(e))];
    void hardware.motion.start(100).catch(() => undefined);
    return () => {
      gone = true;
      off.forEach(u => u());
      void hardware.motion.stop().catch(() => undefined);
    };
  }, [throwing, hardware, to.handle]);

  const alone = state === 'CREATED' && !theyAreHere;
  useEffect(() => {
    if (!alone) {
      setSlow(false);
      return;
    }
    const a = setTimeout(() => setSlow(true), SLOW_MS);
    const b = setTimeout(() => stop('NOBODY'), GIVE_UP_MS);
    return () => {
      clearTimeout(a);
      clearTimeout(b);
    };
  }, [alone, stop]);

  const over = state === 'ABORTED' || room.why !== null;
  const caught = state === 'CAUGHT';
  const title = over ? 'Nothing was sent' : flying ? 'On its way' : ready ? `Flick your phone at ${them}`
    : state === 'LOCKED' ? `Waiting for ${them}'s phone` : `Waiting for ${them}`;
  const body = over ? whyNot(room.why, them) : flying ? 'It lands on their phone in a moment.'
    : ready ? 'Or push the coin off the top of the screen.'
      : state === 'LOCKED' ? 'It lost its connection. It usually comes back in a few seconds.'
        : `Ask them to open Bilyon and tap Catch it.`;

  return (
    <View style={{flex: 1, backgroundColor: t.c.hero}}>
      <StatusBar barStyle="light-content" backgroundColor={t.c.hero} />
      <View style={{paddingTop: insets.top + 8, paddingHorizontal: 20}}>
        <IconButton icon="chevronLeft" label="Back" tone="hero" onPress={onClose} />
      </View>
      {caught ? (
        <View style={{flex: 1, paddingHorizontal: 24, paddingBottom: insets.bottom + 18}} testID="flick-caught">
          <View style={{flex: 1, justifyContent: 'center', gap: 6}}>
            <View style={{width: 58, height: 58, borderRadius: 29, backgroundColor: t.c.primary, alignItems: 'center',
              justifyContent: 'center', marginBottom: 12}}>
              <Icon name="check" size={32} color={t.c.onPrimary} strokeWidth={2.8} />
            </View>
            <Text variant="headline" color={t.c.onHeroMuted}>Caught</Text>
            <Text variant="money" color={t.c.onHero} testID="flick-amount">{formatMinor(amount, currency)}</Text>
            <Text variant="headline" color={t.c.onHero}>by {to.display_name}</Text>
          </View>
          <View style={{gap: 10}}>
            <Button title="Done" tone="hero" onPress={onClose} />
            <Button title="Throw again" kind="ghost" tone="hero" onPress={onAgain} />
          </View>
        </View>
      ) : (
        <>
          <View style={{alignItems: 'center', gap: 8}}>
            <View style={{padding: 5, borderRadius: 40, borderWidth: 2.5, borderStyle: ready || flying ? 'solid' : 'dashed',
              borderColor: ready || flying ? t.c.primary : t.c.onHeroMuted}} testID={ready ? 'they-are-ready' : 'they-are-away'}>
              <Avatar name={to.display_name} size={58} />
            </View>
            <Text variant="headline" color={t.c.onHero}>{to.display_name}</Text>
          </View>
          <ThrowCoin at={over ? 'waiting' : flying ? 'gone' : ready ? 'ready' : 'waiting'} label={formatShort(amount, currency)}
                     size={Math.min(184, Math.max(124, height * 0.21))} onPush={() => fly()} />
          <View style={{paddingHorizontal: 24, paddingBottom: insets.bottom + 18, minHeight: 216, gap: 8}}>
            <Text variant="title" color={t.c.onHero} testID="flick-title">{title}</Text>
            <Text color={refused && !flying && !over ? '#FFD9A0' : t.c.onHeroMuted}>
              {refused && !flying && !over ? refused.message : body}
            </Text>
            <View style={{flex: 1}} />
            {over ? (
              <>
                <Button title="Try again" tone="hero" onPress={onAgain} />
                <Button title="Send it the usual way" kind="ghost" tone="hero" onPress={onUsual} />
              </>
            ) : flying ? null : ready ? (
              <Button title={`Throw ${formatShort(amount, currency)}`} tone="hero" onPress={() => fly()} testID="throw" />
            ) : slow ? <Button title="Send it the usual way" kind="secondary" tone="hero" onPress={onUsual} /> : null}
          </View>
        </>
      )}
    </View>
  );
}

/** Why the throw ended, for the person paying. */
function whyNot(reason: string | null, them: string): string {
  switch (reason) {
    case 'DECLINED': return `${them} said not now.`;
    case 'NOBODY': return `${them} didn't open it.`;
    case 'RECEIVER_LOST': return `${them}'s phone lost its connection.`;
    case 'THROWER_LOST': return 'Your phone lost its connection.';
    case 'FLIGHT_TIMEOUT': return 'It didn\'t land in time.';
    case 'INSUFFICIENT_FUNDS': return 'There isn\'t enough in your wallet.';
    case 'LIMIT_EXCEEDED': return 'It\'s over your spending limit. You can see your limits under Profile.';
    case 'COOLING_OFF': return 'Your PIN was reset recently, so payments are limited until tomorrow.';
    case 'ACCOUNT_FROZEN': return 'Your account is on hold. Contact Bilyon support.';
    case 'RISK_BLOCKED': return 'It looked unusual, so we paused it. Try again later or contact support.';
    default: return `${them} stopped it.`;
  }
}
