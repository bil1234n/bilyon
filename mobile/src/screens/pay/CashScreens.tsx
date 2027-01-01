/** Cash out at an agent (one-time code), and the agent's own tools: cash in, redeem codes, float. */
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {View} from 'react-native';
import {AgentMe, cashoutFee, WithdrawalItem} from '../../api/client';
import {timeLabel} from '../../lib/format';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {uuidv4} from '../../lib/bytes';
import {formatMinor, formatShort, parseMajor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {
  Banner, Button, Card, Chip, Divider, EmptyState, ListItem, Pill, Row, Screen, Section, Segmented, SkeletonList, Text,
  TextField,
} from '../../ui/components';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';
import {Detail} from '../merchant/CheckoutScreen';

const PRESETS = [50_000, 100_000, 200_000, 500_000];

function useCountdown(iso: string | null): string {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!iso) {
      return undefined;
    }
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [iso]);
  if (!iso) {
    return '';
  }
  const s = Math.max(0, Math.floor((new Date(iso).getTime() - now) / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function CashOutScreen({navigation}: MainScreenProps<'CashOut'>): React.JSX.Element {
  const {api, refresh, onEvent} = useApp();
  const confirm = useConfirm();
  const toast = useToast();
  const [rules, setRules] = useState<{bps: number; min: number; max: number} | null>(null);
  const [active, setActive] = useState<WithdrawalItem | null>(null);
  const [amount, setAmount] = useState('0');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = useRef(uuidv4());
  const left = useCountdown(active?.expires_at ?? null);

  const load = useCallback(async () => {
    const r = await api.cashouts();
    setRules(r.fee_rules);
    setActive(cur => {
      const live = r.items.find(w => w.status === 'active' && new Date(w.expires_at).getTime() > Date.now());
      return live ? {...live, code: cur?.id === live.id ? cur.code : live.code} : null;
    });
  }, [api]);
  useEffect(() => {
    void load().catch(e => setError(errorText(e)));
  }, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'cashout.completed' || e.event === 'resync') {
      void load();
      void refresh();
      if (e.event === 'cashout.completed') {
        toast({tone: 'success', title: `Cash withdrawn at ${String(e.data.agent)}`});
      }
    }
  }), [onEvent, load, refresh, toast]);

  const minor = toMinor(amount, 'ETB');
  const fee = rules && minor ? cashoutFee(minor, rules) : 0;

  if (active) {
    return (
      <Screen title="Cash out" onBack={() => navigation.goBack()} footer={(
        <Button title="Cancel code" kind="ghost" loading={busy} onPress={async () => {
          setBusy(true);
          try {
            await api.cancelCashout(active.id);
            await refresh();
            setActive(null);
            key.current = uuidv4();
            toast({tone: 'success', title: 'Cancelled. The money is back in your wallet.'});
          } catch (e) {
            toast({tone: 'danger', title: errorText(e)});
          } finally {
            setBusy(false);
          }
        }} />
      )}>
        <Card style={{alignItems: 'center', paddingVertical: 28}}>
          <Text variant="callout" tone="muted">Show this to the agent</Text>
          {active.code ? (
            <Text variant="display" style={{letterSpacing: 8, marginTop: 10}} selectable testID="cashout-code">
              {active.code.slice(0, 3)} {active.code.slice(3)}
            </Text>
          ) : (
            <Text variant="body" tone="muted" center style={{marginTop: 10}}>
              The code was shown when you created it. Cancel and create a new one if you lost it.
            </Text>
          )}
          <Text variant="headline" style={{marginTop: 12}}>{formatMinor(active.amount, active.currency)} cash</Text>
          <Pill label={`Expires in ${left}`} tone="warning" icon="clock" />
        </Card>
        <Card style={{marginTop: 14}}>
          <Detail label="You get in cash" value={formatMinor(active.amount, active.currency)} />
          <Divider />
          <Detail label="Fee" value={formatMinor(active.fee, active.currency)} />
          <Divider />
          <Detail label="On hold from your wallet" value={formatMinor(active.total, active.currency)} />
        </Card>
        <View style={{marginTop: 14}}>
          <Banner tone="info" icon="shield" title="Give the code only to the agent, in person"
                  message="The agent also needs your phone number. Bilyon staff will never ask for this code." />
        </View>
      </Screen>
    );
  }
  return (
    <Screen title="Cash out" subtitle="At any Bilyon agent" onBack={() => navigation.goBack()} scroll={false} footer={(
      <Button title={minor ? `Get code for ${formatShort(minor, 'ETB')}` : 'Get code'} loading={busy}
              disabled={minor < 1_000 || minor % 100 !== 0} onPress={async () => {
                setBusy(true);
                setError(null);
                try {
                  const w = await api.withStepUp(confirm({title: 'Cash out', subtitle: `Fee ${formatMinor(fee, 'ETB')}`,
                    amount: minor + fee, currency: 'ETB'}), tok => api.createCashout(minor, key.current, tok));
                  setActive(w);
                  void refresh();
                } catch (e) {
                  setError(errorText(e));
                } finally {
                  setBusy(false);
                }
              }} />
    )}>
      <View style={{flex: 1, justifyContent: 'space-between'}}>
        <View>
          <AmountDisplay value={amount} currency="ETB" caption={minor
            ? `${formatShort(minor + fee, 'ETB')} leaves your wallet, with a fee of ${formatShort(fee, 'ETB')}` : 'How much cash do you need?'} />
          <Row gap={8} style={{justifyContent: 'center', marginTop: 10}}>
            {PRESETS.map(p => <Chip key={p} label={formatShort(p, 'ETB').replace('Br\u00A0', '')} active={minor === p}
                                    onPress={() => setAmount(String(p / 100))} />)}
          </Row>
          {error ? <Banner tone="danger" title={error} /> : null}
        </View>
        <View>
          <Text variant="caption" tone="muted" center style={{marginBottom: 8}}>
            You get a code for the agent. If you don't use it within 30 minutes, the money comes back.
          </Text>
          <Keypad whole currency="ETB" onKey={(k: AmountKey) => setAmount(a => pressKey(a, k, 'ETB'))} />
        </View>
      </View>
    </Screen>
  );
}

type Mode = 'in' | 'out' | 'float';

export function AgentScreen({navigation}: MainScreenProps<'Agent'>): React.JSX.Element {
  const {api, refresh} = useApp();
  const confirm = useConfirm();
  const toast = useToast();
  const [me, setMe] = useState<AgentMe | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>('out');
  const [phone, setPhone] = useState('');
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{title: string; sub: string} | null>(null);
  const key = useRef(uuidv4());
  const load = useCallback(async () => setMe(await api.agentMe()), [api]);
  useEffect(() => {
    void load().catch(e => setError(errorText(e)));
  }, [load]);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      if (mode === 'out') {
        const r = await api.agentRedeem(phone, value);
        setDone({title: `Give ${formatMinor(r.give_cash, r.currency)} cash`, sub: `to ${r.customer}`});
      } else if (mode === 'in') {
        const minor = parseMajor(value, 'ETB');
        const r = await api.withStepUp(confirm({title: 'Cash in', subtitle: phone, amount: minor, currency: 'ETB'}),
          tok => api.agentCashIn(phone, minor, key.current, tok));
        setDone({title: `${formatMinor(r.amount, r.currency)} sent to ${r.customer ?? phone}`,
          sub: `You earned ${formatMinor(r.commission, r.currency)}`});
      } else {
        const r = await api.agentTopUp(parseMajor(value, 'ETB'), key.current);
        setDone({title: 'Float topped up', sub: `Float is now ${formatMinor(r.float, 'ETB')}`});
      }
      key.current = uuidv4();
      setPhone('');
      setValue('');
      await load();
      void refresh();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  if (!me) {
    return (
      <Screen title="Agent" onBack={() => navigation.goBack()}>
        {error ? <EmptyState icon="store" title="Not an agent" message={error} /> : <SkeletonList rows={4} />}
      </Screen>
    );
  }
  const valid = mode === 'out' ? /^\d{10}$/.test(phone.replace(/\s/g, '')) && /^\d{6}$/.test(value)
    : mode === 'in' ? /^\d{10}$/.test(phone.replace(/\s/g, '')) && Number(value) >= 10 : Number(value) > 0;
  return (
    <Screen title={me.name} subtitle={`Agent ${me.code}`} onBack={() => navigation.goBack()}>
      <Card>
        <Row style={{justifyContent: 'space-between'}}>
          <View>
            <Text variant="caption" tone="muted">Float</Text>
            <Text variant="title" testID="agent-float">{formatMinor(me.float, me.currency)}</Text>
          </View>
          <View style={{alignItems: 'flex-end'}}>
            <Text variant="caption" tone="muted">Commission today</Text>
            <Text variant="headline">{formatMinor(me.today.commission, me.currency)}</Text>
          </View>
        </Row>
        <Text variant="caption" tone="muted" style={{marginTop: 8}}>
          24 h: {formatMinor(me.today.cash_in, 'ETB')} in, {formatMinor(me.today.cash_out, 'ETB')} out, {me.today.count} customers
        </Text>
      </Card>
      <View style={{marginTop: 16}}>
        <Segmented<Mode> value={mode} onChange={m => {
          setMode(m);
          setDone(null);
          setError(null);
          setValue('');
        }} options={[{value: 'out', label: 'Cash out'}, {value: 'in', label: 'Cash in'}, {value: 'float', label: 'Float'}]} />
      </View>
      {done ? (
        <View style={{marginTop: 14}}><Banner tone="success" icon="check" title={done.title} message={done.sub} /></View>
      ) : null}
      <Section title={mode === 'out' ? "Customer's code" : mode === 'in' ? 'Customer pays you cash' : 'Move from my wallet'}>
        {mode !== 'float' ? (
          <TextField label="Customer's phone" value={phone} onChangeText={setPhone} keyboardType="phone-pad"
                     accessibilityLabel="Customer phone" placeholder="0911 23 45 67" />
        ) : null}
        <TextField label={mode === 'out' ? '6-digit code' : 'Amount in birr'} value={value} onChangeText={setValue}
                   keyboardType="number-pad" accessibilityLabel={mode === 'out' ? 'Withdrawal code' : 'Agent amount'}
                   maxLength={mode === 'out' ? 6 : 9} />
        {error ? <Banner tone="danger" title={error} /> : null}
        <Button title={mode === 'out' ? 'Check code' : mode === 'in' ? 'Send e-money' : 'Top up float'}
                loading={busy} disabled={!valid} onPress={() => void submit()} style={{marginTop: 8}} />
        {mode === 'out' ? (
          <Text variant="caption" tone="faint" style={{marginTop: 8}}>
            Only hand over cash after Bilyon confirms the code. Five wrong codes cancel the customer's request.
          </Text>
        ) : null}
      </Section>
      <Section title="Recent">
        {me.recent.length ? (
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {me.recent.slice(0, 10).map((x, i) => (
              <View key={x.id}>
                {i ? <Divider /> : null}
                <ListItem title={x.kind === 'cash_in' ? 'Cash in' : x.kind === 'cash_out' ? 'Cash out' : 'Float top-up'}
                          subtitle={x.customer ?? timeLabel(x.created_at)}
                          value={formatMinor(x.amount, x.currency)}
                          right={x.commission ? <Pill label={`+${formatMinor(x.commission, x.currency)}`} tone="success" />
                            : undefined} />
              </View>
            ))}
          </Card>
        ) : <Text variant="caption" tone="faint">No transactions yet.</Text>}
      </Section>
    </Screen>
  );
}
