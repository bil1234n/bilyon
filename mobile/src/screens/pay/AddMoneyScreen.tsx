/** Money in: how much, from where, then finish at telebirr, on the M-PESA prompt or on the bank's card page. */
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {ActivityIndicator, AppState, Linking, View} from 'react-native';
import {ApiError, TopUp, TopUpWay} from '../../api/client';
import {formatPhone, nationalDigits} from '../../auth/deviceStore';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {topUpFee} from '../../lib/bank';
import {uuidv4} from '../../lib/bytes';
import {unbroken} from '../../lib/format';
import {formatMinor, formatShort} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Avatar, Banner, Button, Chip, Divider, EmptyState, ListItem, Row, Screen, Sheet, Text, TextField} from '../../ui/components';
import type {IconName} from '../../ui/Icon';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {SuccessView} from './SuccessView';

const PRESETS = [10_000, 50_000, 100_000, 200_000];
const ICON: Record<TopUpWay['code'], IconName> = {telebirr: 'phone', mpesa: 'phone', card: 'card'};

export function AddMoneyScreen({navigation}: MainScreenProps<'AddMoney'>): React.JSX.Element {
  const {api, me, refresh, onEvent} = useApp();
  const [ways, setWays] = useState<TopUpWay[] | null>(null);
  const [most, setMost] = useState(0);
  const [amount, setAmount] = useState('0');
  const [choosing, setChoosing] = useState(false);
  const [asking, setAsking] = useState(false); // M-PESA from a number that isn't theirs
  const [phone, setPhone] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [run, setRun] = useState<TopUp | null>(null);
  const key = useRef(uuidv4());

  const load = useCallback(() => api.topUps().then(r => {
    setWays(r.ways);
    setMost(Math.min(r.maximum, r.left_today));
  }).catch(e => setError(errorText(e))), [api]);
  useEffect(() => {
    void load();
  }, [load]);

  const minor = toMinor(amount, 'ETB');
  const own = me?.user.phone ? formatPhone(nationalDigits(me.user.phone)) : '';

  async function start(way: TopUpWay, number = ''): Promise<void> {
    setBusy(way.code);
    setError(null);
    try {
      const r = await api.startTopUp(way.code, minor, number, key.current);
      setChoosing(false);
      setAsking(false);
      setRun(r);
      if (r.action?.type === 'redirect') {
        void Linking.openURL(r.action.url).catch(() => undefined); // the waiting screen has a button for it too
      }
    } catch (e) {
      if (e instanceof ApiError) {
        key.current = uuidv4(); // the server said no; if it never answered, asking again must mean the same top-up
      }
      setError(errorText(e));
    } finally {
      setBusy(null);
    }
  }

  async function testMoney(): Promise<void> {
    setBusy('test');
    try {
      await api.deposit('ETB', minor);
      await refresh();
      setChoosing(false);
      setRun({id: 'test', method: 'telebirr', name: 'Test', status: 'paid', amount: minor, fee: 0, total: minor, currency: 'ETB',
        action: null, reason: null, entry_id: null, created_at: new Date().toISOString()});
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(null);
    }
  }

  const again = () => {
    key.current = uuidv4();
    if (run?.status === 'paid') {
      setAmount('0');
    }
    setRun(null);
    void load();
  };

  if (run) {
    return <Waiting run={run} setRun={setRun} onAgain={again} onDone={() => navigation.goBack()} onPaid={refresh} onEvent={onEvent} />;
  }
  if (ways?.length === 0) {
    return (
      <Screen title="Add money" onBack={() => navigation.goBack()}>
        <EmptyState icon="cashout" title="Add money at an agent" message="Give them cash and your phone number. It reaches your wallet at once." />
      </Screen>
    );
  }
  return (
    <Screen title="Add money" onBack={() => navigation.goBack()} scroll={false} footer={(
      <Button title="Continue" disabled={!ways || minor < 1_000 || minor > most} onPress={() => {
        setError(null);
        setChoosing(true);
      }} />
    )}>
      <View style={{flex: 1, justifyContent: 'space-between'}}>
        <View>
          <AmountDisplay value={amount} currency="ETB" caption={minor > most && ways
            ? `You can add up to ${formatShort(most, 'ETB')} now` : 'How much do you want to add?'} />
          <Row gap={8} style={{justifyContent: 'center', marginTop: 10}}>
            {PRESETS.map(p => <Chip key={p} label={formatShort(p, 'ETB').replace('Br\u00A0', '')} active={minor === p}
                                    onPress={() => setAmount(String(p / 100))} />)}
          </Row>
          {error && !choosing ? <View style={{marginTop: 14}}><Banner tone="danger" title={error} /></View> : null}
        </View>
        <Keypad whole currency="ETB" onKey={(k: AmountKey) => setAmount(a => pressKey(a, k, 'ETB'))} />
      </View>

      <Sheet visible={choosing} onClose={() => {
        setChoosing(false);
        setAsking(false);
      }} title={asking ? 'Whose M-PESA?' : `Add ${formatMinor(minor, 'ETB')} from`}>
        {asking ? (
          <>
            <TextField label="Safaricom number" value={phone} onChangeText={setPhone} keyboardType="phone-pad" autoFocus
                       placeholder="07 1122 3344" accessibilityLabel="Safaricom number" />
            <Button title="Send the request" loading={busy === 'mpesa'} disabled={!/^7\d{8}$/.test(nationalDigits(phone))}
                    onPress={() => void start((ways ?? []).find(w => w.code === 'mpesa')!, phone)} />
          </>
        ) : (ways ?? []).map((w, i) => {
          const fee = topUpFee(minor, w.fee_bps);
          return (
            <View key={w.code}>
              {i ? <Divider inset={56} /> : null}
              <ListItem title={w.name} testID={`way-${w.code}`} left={<Avatar name={w.code} icon={ICON[w.code]} />}
                        subtitle={w.locked ?? (w.needs_phone && w.own_number ? `We'll ask ${own}` : unbroken(w.hint))}
                        right={busy === w.code ? <ActivityIndicator /> : undefined} chevron={busy === null}
                        value={fee ? `+${formatShort(fee, 'ETB')} fee` : undefined} valueTone="muted" onPress={() => {
                          if (busy) {
                            return;
                          }
                          if (w.locked) {
                            setChoosing(false);
                            navigation.navigate('Verification');
                          } else if (w.needs_phone && !w.own_number) {
                            setAsking(true);
                          } else {
                            void start(w);
                          }
                        }} />
            </View>
          );
        })}
        {!asking && ways?.some(w => w.test) ? (
          <>
            <Divider inset={56} />
            <ListItem title="Test money" subtitle="Arrives at once. Only while you're trying things out" testID="way-test"
                      left={<Avatar name="test" icon="sparkle" />} right={busy === 'test' ? <ActivityIndicator /> : undefined}
                      chevron={busy === null} onPress={() => void testMoney()} />
          </>
        ) : null}
        {error ? <View style={{marginTop: 12}}><Banner tone="danger" title={error} /></View> : null}
      </Sheet>
    </Screen>
  );
}

function Waiting({run, setRun, onAgain, onDone, onPaid, onEvent}: {run: TopUp; setRun(r: TopUp): void; onAgain(): void;
  onDone(): void; onPaid(): Promise<unknown>; onEvent: ReturnType<typeof useApp>['onEvent']}): React.JSX.Element {
  const t = useTheme();
  const {api} = useApp();
  const waiting = run.status === 'waiting';

  const ask = useCallback(() => {
    if (waiting) {
      void api.topUp(run.id).then(r => {
        if (r.status !== 'waiting') {
          setRun(r);
          void onPaid();
        }
      }).catch(() => undefined); // offline for a moment: the next try will do
    }
  }, [api, run.id, waiting, setRun, onPaid]);
  useEffect(() => {
    const timer = setInterval(ask, 3000);
    const back = AppState.addEventListener('change', s => s === 'active' && ask());
    const off = onEvent(e => e.event === 'wallet.topped_up' && ask());
    return () => {
      clearInterval(timer);
      back.remove();
      off();
    };
  }, [ask, onEvent]);

  if (run.status === 'paid') {
    return (
      <Screen scroll={false}>
        <SuccessView title="In your wallet" amount={formatMinor(run.amount, run.currency)}
                     subtitle={run.id === 'test' ? 'Test money' : `From ${run.name}`} onDone={onDone}
                     secondary={{label: 'Add more', onPress: onAgain}} />
      </Screen>
    );
  }
  const open = run.action?.type === 'redirect' ? run.action.url : null;
  return (
    <Screen title="Add money" onBack={onDone} scroll={false} footer={waiting ? (
      <View style={{gap: 10}}>
        {open ? <Button title={run.method === 'card' ? 'Open the card page' : `Open ${run.name}`} onPress={() => void Linking.openURL(open)} /> : null}
        <Button title="Not now" kind="ghost" onPress={onDone} />
      </View>
    ) : <Button title="Try again" onPress={onAgain} />}>
      <View style={{flex: 1, alignItems: 'center', justifyContent: 'center', gap: 10, paddingHorizontal: 12}} testID="top-up-wait">
        {waiting ? <ActivityIndicator size="large" color={t.c.accent} style={{marginBottom: 14}} />
          : <View style={{marginBottom: 6}}><Avatar name="no" icon={run.status === 'returned' ? 'undo' : 'close'} size={72} /></View>}
        <Text variant="title" center>
          {waiting ? (run.action?.type === 'phone' ? 'Look at your phone' : run.method === 'card' ? 'Finish on the card page' : `Finish at ${run.name}`)
            : 'Nothing was added'}
        </Text>
        <Text variant="body" tone="muted" center>
          {waiting
            ? run.action?.type === 'phone'
              ? `We sent a request to ${run.action.phone}. Type the ${unbroken(run.name)} PIN there.`
              : `${formatMinor(run.total, run.currency)} in all. Come back here afterwards: the money shows up by itself.`
            : run.status === 'returned' ? `${run.reason ?? 'The amount was different'}, so it goes back to where it came from.`
              : run.reason ?? 'The payment didn\'t go through.'}
        </Text>
        {waiting ? <Text variant="caption" tone="faint" center style={{marginTop: 6}}>You can also close this. We'll tell you when it arrives.</Text> : null}
      </View>
    </Screen>
  );
}
