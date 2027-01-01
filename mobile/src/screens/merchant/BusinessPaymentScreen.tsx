import React, {useState} from 'react';
import {View} from 'react-native';
import {MerchantPayment} from '../../api/client';
import {dateLabel, payerIcon, stamp, timeLabel} from '../../lib/format';
import {formatMinor, parseMajor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Avatar, Banner, Button, Card, Chip, Divider, Pill, Row, Screen, Sheet, Text, TextField} from '../../ui/components';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';
import {STATUS_TONE, STATUS_WORD} from './BusinessScreen';
import {Detail} from './CheckoutScreen';

/** One sale, seen by the business: who paid, fees, refunds, and charging money that was set aside. */
const HOW: Record<MerchantPayment['channel'], string> = {checkout: 'Checkout page', push: 'Asked on their phone',
  buy_goods: 'Till number', link: 'Payment link', invoice: 'Invoice', subscription: 'Subscription', touch: 'Phones touched',
  guest: 'On your phone'};
const WITH: Record<MerchantPayment['method'], string> = {bilyon: 'Bilyon', telebirr: 'telebirr', mpesa: 'M-PESA', card: 'Card'};

export function BusinessPaymentScreen({navigation, route}: MainScreenProps<'BusinessPayment'>): React.JSX.Element {
  const {api} = useApp();
  const toast = useToast();
  const [p, setP] = useState<MerchantPayment>(route.params.payment);
  const [refunding, setRefunding] = useState(false);
  const [charging, setCharging] = useState(false);
  const [mode, setMode] = useState<'full' | 'part'>('full');
  const [amount, setAmount] = useState('');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function refund(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const minor = mode === 'full' ? null : parseMajor(amount, p.currency);
      const r = await api.refund(p.tx_ref, minor, reason.trim(), undefined, p.merchant.id);
      toast({tone: 'success', title: r.status === 'pending' ? `${formatMinor(r.amount, r.currency)} is on its way back`
        : `Refunded ${formatMinor(r.amount, r.currency)}`});
      setP(await api.verifyCheckout(p.tx_ref, p.merchant.id));
      setRefunding(false);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function charge(all: boolean): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const done = await api.charge(p.tx_ref, all ? null : parseMajor(amount, p.currency), p.merchant.id);
      toast({tone: 'success', title: `Charged ${formatMinor(done.amount, done.currency)}`});
      setP(done);
      setCharging(false);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function letGo(): Promise<void> {
    setBusy(true);
    try {
      setP(await api.cancelCheckout(p.tx_ref, p.merchant.id));
      toast({tone: 'info', title: 'The money is back with the customer'});
    } catch (e) {
      toast({tone: 'danger', title: errorText(e)});
    } finally {
      setBusy(false);
    }
  }

  const held = p.status === 'authorized';
  const who = p.customer?.name ?? p.payer ?? 'Customer';

  return (
    <Screen title="Payment" onBack={() => navigation.goBack()} footer={held ? (
      <View style={{gap: 10}}>
        <Button title={`Charge ${formatMinor(p.amount, p.currency)}`} loading={busy && !charging} disabled={busy}
                onPress={() => void charge(true)} testID="charge-all" />
        <Row gap={10}>
          <Button title="Charge less" kind="secondary" style={{flex: 1}} disabled={busy} onPress={() => setCharging(true)} />
          <Button title="Let it go" kind="ghost" style={{flex: 1}} disabled={busy} onPress={letGo} />
        </Row>
      </View>
    ) : p.refundable > 0 ? (
      <Button title="Refund" kind="secondary" icon="undo" onPress={() => setRefunding(true)} />
    ) : undefined}>
      <View style={{alignItems: 'center', marginTop: 8}}>
        <Avatar name={who} size={60} icon={payerIcon(p)} />
        <Text variant="callout" tone="muted" style={{marginTop: 10}}>{who}</Text>
        <Text variant="display" style={{marginTop: 4}}>{formatMinor(p.amount, p.currency)}</Text>
        <Row gap={8} style={{marginTop: 8}}>
          <Pill label={STATUS_WORD[p.status] ?? p.status} tone={STATUS_TONE[p.status]} />
          {p.amount_refunded ? <Pill label={`${formatMinor(p.amount_refunded, p.currency)} refunded`} icon="undo" />
            : null}
        </Row>
      </View>
      {held && p.capture_before ? (
        <View style={{marginTop: 18}}>
          <Banner tone="info" icon="clock" title="This money is set aside for you"
                  message={`Charge it by ${dateLabel(p.capture_before)}, ${timeLabel(p.capture_before)}. After that it goes back to the customer.`} />
        </View>
      ) : null}
      <Card style={{marginTop: 22}}>
        <Detail label="Receipt no." value={p.ref_id} mono />
        <Divider />
        <Detail label="Your reference" value={p.tx_ref} mono />
        <Divider />
        <Detail label="How they paid" value={p.method === 'bilyon' ? HOW[p.channel] : `${WITH[p.method]}, ${p.payer ?? ''}`} />
        {p.customer?.phone ? (<><Divider /><Detail label="Phone" value={p.customer.phone} /></>) : null}
        {p.paid_at ? (<><Divider /><Detail label="Fee" value={formatMinor(p.fee, p.currency)} /></>) : null}
        {p.shares.filter(s => s.amount > 0).map(s => (
          <React.Fragment key={s.partner}><Divider /><Detail label={`To ${s.business}`} value={formatMinor(s.amount, p.currency)} />
          </React.Fragment>
        ))}
        {p.paid_at ? (<><Divider /><Detail label="You received" value={formatMinor(p.net, p.currency)} /></>) : null}
        <Divider />
        <Detail label="Date" value={stamp(p.paid_at ?? p.created_at)} />
      </Card>
      <Sheet visible={refunding} onClose={() => setRefunding(false)} title="Refund payment">
        <Row gap={8} style={{marginBottom: 14}}>
          <Chip label={`All of it, ${formatMinor(p.refundable, p.currency)}`} active={mode === 'full'}
                onPress={() => setMode('full')} />
          <Chip label="Partial" active={mode === 'part'} onPress={() => setMode('part')} />
        </Row>
        {mode === 'part' ? (
          <TextField label={`Amount (${p.currency})`} value={amount} onChangeText={setAmount} keyboardType="decimal-pad"
                     placeholder="0.00" accessibilityLabel="Refund amount" />
        ) : null}
        <TextField label="Reason (customer sees this)" value={reason} onChangeText={setReason} maxLength={140}
                   placeholder="Item out of stock" accessibilityLabel="Refund reason" />
        {error ? <View style={{marginBottom: 12}}><Banner tone="danger" title={error} /></View> : null}
        <Text variant="caption" tone="muted" style={{marginBottom: 12}}>
          {p.method === 'bilyon' ? "The money goes back to the customer's wallet at once" : `The money goes back over ${WITH[p.method]}, which can take a while`}
          , out of your business balance. The fee isn't returned.
        </Text>
        <Button title="Refund now" kind="danger" loading={busy} onPress={refund}
                disabled={mode === 'part' && !amount} />
      </Sheet>
      <Sheet visible={charging} onClose={() => setCharging(false)} title="Charge less">
        <TextField label={`Amount (${p.currency}), up to ${formatMinor(p.amount, p.currency)}`} value={amount} onChangeText={setAmount}
                   keyboardType="decimal-pad" placeholder="0.00" accessibilityLabel="Amount to charge" />
        {error ? <View style={{marginBottom: 12}}><Banner tone="danger" title={error} /></View> : null}
        <Text variant="caption" tone="muted" style={{marginBottom: 12}}>The rest goes back to {who} right away.</Text>
        <Button title="Charge this much" loading={busy} disabled={!amount} onPress={() => void charge(false)} />
      </Sheet>
    </Screen>
  );
}
