import React, {useCallback, useEffect, useRef, useState} from 'react';
import {Share, View} from 'react-native';
import {Biller, BillLookup, BillPaymentItem} from '../../api/client';
import {stamp} from '../../lib/format';
import {uuidv4} from '../../lib/bytes';
import {formatMinor, formatShort, parseMajor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Avatar, Banner, Button, Card, Chip, Divider, Row, Screen, SkeletonList, Text, TextField, Toggle} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {Detail} from '../merchant/CheckoutScreen';
import {CATEGORY} from './BillsScreen';

function localPhone(e164?: string | null): string {
  return e164?.startsWith('+251') ? `0${e164.slice(4)}` : '';
}

/** One biller: account -> check name / amount due -> amount -> PIN -> receipt (with token for prepaid power). */
export function BillPayScreen({navigation, route}: MainScreenProps<'BillPay'>): React.JSX.Element {
  const t = useTheme();
  const {api, me, refresh} = useApp();
  const confirm = useConfirm();
  const [biller, setBiller] = useState<Biller | null>(null);
  const [account, setAccount] = useState(route.params.account ?? '');
  const [info, setInfo] = useState<BillLookup | null>(null);
  const [amount, setAmount] = useState('');
  const [save, setSave] = useState(false);
  const [busy, setBusy] = useState<'lookup' | 'pay' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = useRef(uuidv4());

  useEffect(() => {
    api.billers().then(r => {
      const b = r.items.find(x => x.code === route.params.biller) ?? null;
      setBiller(b);
      if (b?.category === 'airtime' && !route.params.account) {
        setAccount(localPhone(me?.user.phone));
      }
    }).catch(e => setError(errorText(e)));
  }, [api, me, route.params]);

  async function check(): Promise<void> {
    if (!biller) {
      return;
    }
    setBusy('lookup');
    setError(null);
    try {
      const r = await api.billLookup(biller.code, account);
      setInfo(r);
      if (r.amount_due) {
        setAmount((r.amount_due / 100).toFixed(2));
      }
    } catch (e) {
      setInfo(null);
      setError(errorText(e));
    } finally {
      setBusy(null);
    }
  }

  async function pay(): Promise<void> {
    if (!biller || !info) {
      return;
    }
    setBusy('pay');
    setError(null);
    try {
      const minor = parseMajor(amount, 'ETB');
      const bill = await api.withStepUp(confirm({title: biller.name, subtitle: `${info.account_name}, ${info.account_number}`,
        amount: minor, currency: 'ETB'}),
      tok => api.payBill({biller: biller.code, account_number: info.account_number, amount: minor,
        save_as: save ? info.account_name.split(' ')[0] : ''}, key.current, tok));
      void refresh();
      navigation.replace('BillReceipt', {bill});
    } catch (e) {
      setError(errorText(e));
      setBusy(null);
    }
  }

  if (!biller) {
    return <Screen title="Pay bill" onBack={() => navigation.goBack()}>{error ? <Banner tone="danger" title={error} />
      : <SkeletonList rows={3} />}</Screen>;
  }
  const postpaid = biller.kind === 'postpaid';
  const minor = (() => {
    try {
      return parseMajor(amount || '0', 'ETB');
    } catch {
      return 0;
    }
  })();
  return (
    <Screen title={biller.name} onBack={() => navigation.goBack()} footer={info ? (
      <Button title={minor ? `Pay ${formatMinor(minor, 'ETB')}` : 'Pay'} size="lg" icon="lock" onPress={pay}
              loading={busy === 'pay'} disabled={!minor || busy !== null} />
    ) : (
      <Button title="Continue" onPress={check} loading={busy === 'lookup'} disabled={account.trim().length < 6} />
    )}>
      <Row gap={14} style={{marginBottom: 20}}>
        <Avatar name={biller.code} icon={CATEGORY[biller.category]?.icon ?? 'receipt'} size={52} />
        <View style={{flex: 1}}>
          <Text variant="subhead">{biller.name}</Text>
          <Text variant="caption" tone="muted">{postpaid ? 'We look up what you owe' : 'Prepaid. Choose an amount.'}</Text>
        </View>
      </Row>
      <TextField label={biller.account_label} value={account} onChangeText={v => {
        setAccount(v);
        setInfo(null);
      }} keyboardType="number-pad" placeholder={biller.category === 'airtime' ? '09 1234 5678' : ''}
                 accessibilityLabel={biller.account_label} icon={CATEGORY[biller.category]?.icon} />
      {info ? (
        <Card style={{marginBottom: 16}}>
          <Row gap={10}><Icon name="check" color={t.c.success} /><Text variant="subhead">{info.account_name}</Text></Row>
          {postpaid && info.amount_due ? (
            <>
              <Divider />
              <Detail label="Amount due" value={formatMinor(info.amount_due, 'ETB')} />
              {info.due_date ? <Detail label="Due" value={info.due_date} /> : null}
            </>
          ) : null}
        </Card>
      ) : null}
      {info && !postpaid ? (
        <>
          <TextField label="Amount (birr)" value={amount} onChangeText={setAmount} keyboardType="decimal-pad"
                     placeholder="0.00" accessibilityLabel="Amount" />
          <Row gap={8} wrap style={{marginBottom: 16}}>
            {biller.presets.map(p => <Chip key={p} label={formatShort(p, 'ETB')} active={minor === p}
                                           onPress={() => setAmount((p / 100).toFixed(2))} />)}
          </Row>
        </>
      ) : null}
      {info ? (
        <Row style={{justifyContent: 'space-between', marginBottom: 12}}>
          <Text variant="callout">Save this account</Text>
          <Toggle value={save} onChange={setSave} label="Save account" />
        </Row>
      ) : null}
      {error ? <Banner tone="danger" title={error} /> : null}
    </Screen>
  );
}

/** Receipt; for prepaid electricity the 20-digit token is the thing you need, so it's big and shareable. */
export function BillReceiptScreen({navigation, route}: MainScreenProps<'BillReceipt'>): React.JSX.Element {
  const t = useTheme();
  const {api, onEvent, refresh} = useApp();
  const [b, setB] = useState<BillPaymentItem>(route.params.bill);
  const [checking, setChecking] = useState(false);
  const reload = useCallback(async () => {
    const found = (await api.bills()).items.find(x => x.id === b.id);
    if (found) {
      setB(found);
    }
  }, [api, b.id]);
  useEffect(() => onEvent(e => {
    if (e.event === 'resync' || ((e.event === 'bill.paid' || e.event === 'bill.refunded') && e.data.bill_id === b.id)) {
      void reload();
      void refresh();
    }
  }), [onEvent, reload, refresh, b.id]);
  const pending = b.status === 'pending';
  const refunded = b.status === 'refunded';
  const share = () => Share.share({message: [`${b.biller_name}`, `Account ${b.account_number} (${b.account_name})`,
    `Amount ${formatMinor(b.amount, b.currency)}`, `Receipt ${b.receipt_no}`, b.token ? `Token ${b.token}` : '']
    .filter(Boolean).join('\n')});
  const tone = pending ? t.c.warning : refunded ? t.c.textMuted : t.c.success;
  const soft = pending ? t.c.warningSoft : refunded ? t.c.surfaceAlt : t.c.successSoft;
  return (
    <Screen footer={(
      <View style={{gap: 10}}>
        <Button title="Done" onPress={() => navigation.popToTop()} />
        {pending ? (
          <Button title="Check status" kind="ghost" icon="refresh" loading={checking} onPress={async () => {
            setChecking(true);
            try {
              await reload();
            } finally {
              setChecking(false);
            }
          }} />
        ) : !refunded ? <Button title="Share receipt" kind="ghost" icon="share" onPress={share} /> : null}
      </View>
    )}>
      <View style={{alignItems: 'center', marginTop: 24}}>
        <View style={{width: 84, height: 84, borderRadius: 42, backgroundColor: soft, alignItems: 'center',
          justifyContent: 'center'}}>
          <Icon name={pending ? 'clock' : refunded ? 'undo' : 'check'} size={44} color={tone} strokeWidth={2.6} />
        </View>
        <Text variant="headline" style={{marginTop: 16}} testID="bill-status">
          {pending ? 'Processing' : refunded ? 'Refunded' : 'Paid'}
        </Text>
        <Text variant="display" style={{marginTop: 4}}>{formatMinor(b.amount, b.currency)}</Text>
        <Text variant="callout" tone="muted">{b.biller_name}</Text>
      </View>
      {pending ? (
        <View style={{marginTop: 20}}>
          <Banner tone="warning" icon="clock" title={`Waiting for ${b.biller_name} to confirm`}
                  message="Your money is on hold, not lost. If it doesn't go through, it comes back to your wallet automatically." />
        </View>
      ) : null}
      {refunded ? (
        <View style={{marginTop: 20}}>
          <Banner tone="info" icon="undo" title="The money is back in your wallet"
                  message={b.failure_reason ?? `${b.biller_name} couldn't complete the payment.`} />
        </View>
      ) : null}
      {b.token ? (
        <Card style={{marginTop: 24, alignItems: 'center', backgroundColor: t.c.primarySoft}}>
          <Text variant="caption" tone="primary" style={{fontWeight: '700'}}>Your token. Type it into your meter.</Text>
          <Text variant="title" selectable style={{letterSpacing: 2, marginTop: 8}} testID="bill-token">{b.token}</Text>
          {b.units ? <Text variant="caption" tone="muted" style={{marginTop: 4}}>{b.units}</Text> : null}
        </Card>
      ) : null}
      <Card style={{marginTop: 16}}>
        <Detail label="Account" value={`${b.account_name}, ${b.account_number}`} />
        {b.receipt_no ? <><Divider /><Detail label="Receipt no." value={b.receipt_no} mono /></> : null}
        <Divider />
        <Detail label="Date" value={stamp(b.created_at)} />
      </Card>
    </Screen>
  );
}
