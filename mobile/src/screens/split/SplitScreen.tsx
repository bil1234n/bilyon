/** Split a bill: how much, who was there, send. People you've paid before are one tap away. */
import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {Pressable, ScrollView, View} from 'react-native';
import type {Counterparty, SplitBill} from '../../api/client';
import {config} from '../../config';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {uuidv4} from '../../lib/bytes';
import {firstName, relativeTime} from '../../lib/format';
import {formatMinor, formatShort} from '../../lib/money';
import {shareOut} from '../../lib/split';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Avatar, Banner, Button, Card, Divider, EmptyState, IconButton, ListItem, Pill, Row, Screen, Sheet, Text, TextField}
  from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {RecipientPicker} from '../pay/RecipientPicker';
import {BillView, useBill} from './BillView';
import {ShakeSheet} from './ShakeSheet';

const MAX_PEOPLE = 20;
interface Person {
  handle: string;
  name: string;
  /** Set by hand; null shares equally. */
  amount: number | null;
}
type Step = 'amount' | 'people' | 'bill' | 'bills';

export function SplitScreen({navigation, route}: MainScreenProps<'Split'>): React.JSX.Element {
  const t = useTheme();
  const {api, session} = useApp();
  const ccy = config.defaultCurrency;
  const [step, setStep] = useState<Step>(route.params?.billId ? 'bill' : 'amount');
  const [amount, setAmount] = useState('0');
  const [memo, setMemo] = useState('');
  const [people, setPeople] = useState<Person[]>([]);
  const [includeMe, setIncludeMe] = useState(true);
  const [recent, setRecent] = useState<Counterparty[]>([]);
  const [adding, setAdding] = useState(false);
  const [shaking, setShaking] = useState(false);
  const [editing, setEditing] = useState<Person | null>(null);
  const [typed, setTyped] = useState('0');
  const [bills, setBills] = useState<SplitBill[] | null>(null);
  const [billId, setBillId] = useState<string | null>(route.params?.billId ?? null);
  const [sent, setSent] = useState<SplitBill | null>(null);
  const [bill, reload] = useBill(billId, sent);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = useRef(uuidv4());

  const total = toMinor(amount, ccy);
  const shares = useMemo(() => shareOut(total, people.map(p => p.amount), includeMe), [total, people, includeMe]);
  const asked = shares ? total - shares.mine : 0;
  const suggestions = recent.filter(c => c.handle !== session?.user.handle && !people.some(p => p.handle === c.handle));

  useEffect(() => {
    api.recentContacts().then(r => setRecent(r.items)).catch(() => undefined);
    api.splitBills().then(setBills).catch(() => setBills([]));
  }, [api]);

  const add = useCallback((found: {handle: string; name: string}[]) => {
    setPeople(prev => [...prev, ...found.filter(f => !prev.some(p => p.handle === f.handle)).map(f => ({...f, amount: null}))]
      .slice(0, MAX_PEOPLE));
    setError(null);
  }, []);
  const onShaken = useCallback((found: {handle: string; name: string}[]) => {
    add(found);
    setShaking(false);
  }, [add]);

  async function send(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const b = await api.splitBill({total_amount: total, currency: ccy, memo: memo.trim(), include_me: includeMe,
        people: people.map(p => ({handle: p.handle, ...(p.amount === null ? {} : {amount: p.amount})}))}, key.current);
      key.current = uuidv4();
      setSent(b);
      setBillId(b.id);
      setStep('bill');
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  if (step === 'bill') {
    const back = (): void => (route.params?.billId || sent ? navigation.goBack() : setStep('bills'));
    return (
      <Screen title={bill ? formatShort(bill.total_amount, bill.currency) : 'Bill'} onBack={back}
              subtitle={bill ? `Split between ${bill.people.length + (bill.own_share > 0 ? 1 : 0)}` : undefined}
              footer={sent ? <Button title="Done" onPress={() => navigation.goBack()} /> : undefined}>
        {bill ? <BillView bill={bill} reload={reload} /> : null}
      </Screen>
    );
  }

  if (step === 'bills') {
    return (
      <Screen title="Your bills" onBack={() => setStep('amount')}>
        {bills?.length ? (
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {bills.map((b, i) => (
              <View key={b.id}>
                {i ? <Divider /> : null}
                <ListItem title={b.memo || 'Shared bill'} subtitle={`${formatShort(b.total_amount, b.currency)}, ${relativeTime(b.created_at)}`}
                          right={b.settled ? <Pill label="All in" tone="success" icon="check" />
                            : <Pill label={`${formatShort(b.asked - b.collected, b.currency)} to come`} tone="warning" />}
                          chevron onPress={() => {
                            setBillId(b.id);
                            setStep('bill');
                          }} />
              </View>
            ))}
          </Card>
        ) : <EmptyState icon="receipt" title="No bills yet" message="Bills you split show up here, with who has paid." />}
      </Screen>
    );
  }

  if (step === 'amount') {
    return (
      <Screen title="Split a bill" onBack={() => navigation.goBack()} scroll={false}
              right={bills?.length ? <IconButton icon="receipt" label="Your bills" onPress={() => setStep('bills')} /> : undefined}
              footer={<Button title="Continue" disabled={total < 200} onPress={() => setStep('people')} />}>
        <View style={{flex: 1, justifyContent: 'space-between'}}>
          <View>
            <AmountDisplay value={amount} currency={ccy} caption="The whole bill" />
            <TextField placeholder="What was it? Lunch, taxi, rent" accessibilityLabel="What was it for" value={memo}
                       onChangeText={setMemo} maxLength={60} style={{marginTop: 10}} />
            <Pressable accessibilityRole="button" accessibilityLabel="Join a friend's bill" onPress={() => setShaking(true)}
                       style={{flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, minHeight: 44}}>
              <Icon name="people" size={19} color={t.c.accent} />
              <Text variant="callout" tone="primary">Somebody else has the bill? Join by shaking</Text>
            </Pressable>
          </View>
          <Keypad currency={ccy} onKey={(k: AmountKey) => setAmount(a => pressKey(a, k, ccy))} />
        </View>
        <ShakeSheet visible={shaking} total={null} onClose={() => setShaking(false)} onFound={() => undefined} />
      </Screen>
    );
  }

  const count = people.length;
  const title = !count ? 'Add who was there' : `Ask ${count === 1 ? firstName((people[0] as Person).name) : `${count} people`} for ${formatShort(asked, ccy)}`;
  return (
    <Screen title={`Split ${formatShort(total, ccy)}`} subtitle={memo || undefined} onBack={() => setStep('amount')}
            footer={<Button title={title} disabled={!count || !shares || asked <= 0} loading={busy} onPress={() => void send()} />}>
      <Card padded={false} style={{paddingHorizontal: 16}}>
        <ListItem title="You" subtitle={includeMe ? 'You already paid this part' : 'Not part of this bill'} left={<Avatar name={session?.user.display_name ?? 'You'} />}
                  value={shares ? formatMinor(shares.mine, ccy) : ''} valueTone={includeMe ? undefined : 'muted'} />
        {people.map((p, i) => (
          <View key={p.handle}>
            <Divider inset={56} />
            <Row gap={12} style={{paddingVertical: 10}}>
              <Avatar name={p.name} />
              <Text variant="subhead" numberOfLines={1} style={{flex: 1}}>{p.name}</Text>
              <Pressable accessibilityRole="button" accessibilityLabel={`Change ${p.name}'s share`} onPress={() => {
                setTyped(p.amount === null ? '0' : String(p.amount / 100));
                setEditing(p);
              }} style={({pressed}) => ({minHeight: 40, paddingHorizontal: 12, borderRadius: 12, justifyContent: 'center',
                backgroundColor: p.amount !== null ? t.c.accentSoft : pressed ? t.c.border : t.c.surfaceAlt})}>
                <Text variant="subhead" color={p.amount !== null ? t.c.accent : t.c.text} style={{fontVariant: ['tabular-nums']}}>
                  {shares ? formatMinor(shares.amounts[i] ?? 0, ccy) : formatMinor(p.amount ?? 0, ccy)}
                </Text>
              </Pressable>
            </Row>
          </View>
        ))}
      </Card>
      {!shares && count ? <Banner tone="danger" title="The shares are more than the bill" message="Make one of them smaller." /> : null}
      {count ? (
        <Pressable accessibilityRole="button" onPress={() => setIncludeMe(x => !x)} style={{minHeight: 44, justifyContent: 'center'}}>
          <Text variant="callout" tone="primary">{includeMe ? 'This bill wasn\'t mine, leave me out' : 'Count me in after all'}</Text>
        </Pressable>
      ) : null}
      {error ? <Banner tone="danger" title="Nobody was asked" message={error} /> : null}

      <Text variant="headline" style={{marginTop: count ? 14 : 28, marginBottom: 14}}>Who was there?</Text>
      {suggestions.length ? (
        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{gap: 16, paddingBottom: 18}}>
          {suggestions.slice(0, 12).map(c => (
            <Pressable key={c.handle} accessibilityRole="button" accessibilityLabel={`Add ${c.display_name}`}
                       onPress={() => add([{handle: c.handle, name: c.display_name}])} style={{alignItems: 'center', width: 62, gap: 6}}>
              <Avatar name={c.display_name} size={54} />
              <Text variant="caption" numberOfLines={1}>{firstName(c.display_name)}</Text>
            </Pressable>
          ))}
        </ScrollView>
      ) : null}
      <Row gap={10}>
        <Button title="By number" icon="plus" kind="secondary" size="md" style={{flex: 1}} onPress={() => setAdding(true)} />
        <Button title="By shaking" icon="phone" kind="secondary" size="md" style={{flex: 1}} onPress={() => setShaking(true)} />
      </Row>

      <Sheet visible={adding} onClose={() => setAdding(false)} title="Who was there?">
        <View style={{minHeight: 280}}>
          <RecipientPicker onPick={e => {
            add([{handle: e.handle, name: e.display_name}]);
            setAdding(false);
          }} />
        </View>
      </Sheet>
      <ShakeSheet visible={shaking} total={total} onClose={() => setShaking(false)} onFound={onShaken} />
      <Sheet visible={!!editing} onClose={() => setEditing(null)} title={editing ? `${firstName(editing.name)}'s share` : undefined}>
        <AmountDisplay value={typed} currency={ccy} />
        <Keypad currency={ccy} height={52} onKey={(k: AmountKey) => setTyped(a => pressKey(a, k, ccy))} />
        <View style={{gap: 10, marginTop: 10}}>
          <Button title={`Set to ${formatShort(toMinor(typed, ccy), ccy)}`} disabled={toMinor(typed, ccy) <= 0} onPress={() => {
            setPeople(prev => prev.map(p => (p.handle === editing?.handle ? {...p, amount: toMinor(typed, ccy)} : p)));
            setEditing(null);
          }} />
          {editing?.amount !== null ? (
            <Button title="Share equally instead" kind="ghost" onPress={() => {
              setPeople(prev => prev.map(p => (p.handle === editing?.handle ? {...p, amount: null} : p)));
              setEditing(null);
            }} />
          ) : null}
          <Button title="Take off the bill" kind="ghost" onPress={() => {
            setPeople(prev => prev.filter(p => p.handle !== editing?.handle));
            setEditing(null);
          }} />
        </View>
      </Sheet>
    </Screen>
  );
}
