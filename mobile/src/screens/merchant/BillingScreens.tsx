/** Paying a merchant's payment link or invoice, subscribing to a plan, and managing my subscriptions. */
import React, {useCallback, useEffect, useState} from 'react';
import {View} from 'react-native';
import {InvoiceItem, PaymentLinkItem, PlanItem, SubscriptionItem} from '../../api/client';
import {dateLabel} from '../../lib/format';
import {formatMinor, parseMajor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {
  Avatar, Banner, Button, Card, Divider, EmptyState, ListItem, Pill, Row, Screen, Section, SkeletonList, Text,
  TextField,
} from '../../ui/components';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';
import {Detail} from './CheckoutScreen';

function MerchantHeader({name, code, sub}: {name: string; code: string; sub?: string}): React.JSX.Element {
  return (
    <View style={{alignItems: 'center', marginTop: 8, marginBottom: 18}}>
      <Avatar name={name} size={64} />
      <Text variant="headline" style={{marginTop: 10}}>{name}</Text>
      <Text variant="caption" tone="muted">Merchant {code}{sub ? `, ${sub}` : ''}</Text>
    </View>
  );
}

export function PayLinkScreen({navigation, route}: MainScreenProps<'PayLink'>): React.JSX.Element {
  const {api} = useApp();
  const [link, setLink] = useState<PaymentLinkItem | null>(null);
  const [amount, setAmount] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.paymentLink(route.params.slug).then(setLink).catch(e => setError(errorText(e)));
  }, [api, route.params.slug]);

  if (!link) {
    return <Screen title="Payment link" onBack={() => navigation.goBack()}>
      {error ? <EmptyState icon="link" title="Can't open this link" message={error} /> : <SkeletonList rows={3} />}</Screen>;
  }
  const open = link.amount === null;
  return (
    <Screen title="Payment link" onBack={() => navigation.goBack()} footer={(
      <Button title="Continue" size="lg" loading={busy} disabled={!link.active || (open && !amount)} onPress={async () => {
        setBusy(true);
        setError(null);
        try {
          const p = await api.checkoutForLink(link.slug, open ? parseMajor(amount, link.currency) : undefined);
          navigation.replace('Checkout', {id: p.id});
        } catch (e) {
          setError(errorText(e));
          setBusy(false);
        }
      }} />
    )}>
      <MerchantHeader name={link.merchant.name} code={link.merchant.short_code} />
      <Card style={{alignItems: 'center'}}>
        <Text variant="subhead">{link.title}</Text>
        {link.description ? <Text variant="callout" tone="muted" center style={{marginTop: 4}}>{link.description}</Text> : null}
        {!open ? <Text variant="display" style={{marginTop: 10}}>{formatMinor(link.amount ?? 0, link.currency)}</Text> : null}
        {!link.active ? <Pill label="No longer active" tone="danger" /> : null}
      </Card>
      {open ? (
        <View style={{marginTop: 16}}>
          <TextField label={`Amount (${link.currency})${link.min_amount ? `, at least ${formatMinor(link.min_amount, link.currency)}` : ''}`}
                     value={amount} onChangeText={setAmount} keyboardType="decimal-pad" placeholder="0.00"
                     accessibilityLabel="Amount" />
        </View>
      ) : null}
      {error ? <Banner tone="danger" title={error} /> : null}
    </Screen>
  );
}

export function InvoiceScreen({navigation, route}: MainScreenProps<'Invoice'>): React.JSX.Element {
  const {api} = useApp();
  const [inv, setInv] = useState<InvoiceItem | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.invoice(route.params.id).then(setInv).catch(e => setError(errorText(e)));
  }, [api, route.params.id]);
  if (!inv) {
    return <Screen title="Invoice" onBack={() => navigation.goBack()}>
      {error ? <EmptyState icon="receipt" title="Can't open this invoice" message={error} /> : <SkeletonList rows={4} />}</Screen>;
  }
  return (
    <Screen title={`Invoice ${inv.number}`} onBack={() => navigation.goBack()} footer={inv.status === 'open' ? (
      <Button title={`Pay ${formatMinor(inv.total, inv.currency)}`} size="lg" icon="lock" loading={busy} onPress={async () => {
        setBusy(true);
        try {
          navigation.replace('Checkout', {id: (await api.checkoutForInvoice(inv.id)).id});
        } catch (e) {
          setError(errorText(e));
          setBusy(false);
        }
      }} />
    ) : undefined}>
      <MerchantHeader name={inv.merchant.name} code={inv.merchant.short_code}
                      sub={inv.status === 'paid' ? 'Paid' : inv.overdue ? 'Overdue' : `Due ${inv.due_date}`} />
      <Card>
        {inv.items.map((it, i) => (
          <View key={i}>
            {i ? <Divider /> : null}
            <Row style={{justifyContent: 'space-between', paddingVertical: 8}} gap={12}>
              <View style={{flex: 1}}><Text variant="callout">{it.description}</Text>
                <Text variant="caption" tone="muted">{it.quantity} × {formatMinor(it.unit_amount, inv.currency)}</Text></View>
              <Text variant="callout" style={{fontWeight: '600'}}>{formatMinor(it.amount, inv.currency)}</Text>
            </Row>
          </View>
        ))}
        <Divider />
        <Detail label="Subtotal" value={formatMinor(inv.subtotal, inv.currency)} />
        {inv.tax_bps ? <Detail label={`VAT (${inv.tax_bps / 100}%)`} value={formatMinor(inv.tax, inv.currency)} /> : null}
        <Detail label="Total" value={formatMinor(inv.total, inv.currency)} />
      </Card>
      {inv.memo ? <Text variant="callout" tone="muted" style={{marginTop: 12}}>{inv.memo}</Text> : null}
      {inv.status === 'paid' ? <View style={{marginTop: 12}}><Banner tone="success" icon="check" title="Paid. Thank you!" /></View> : null}
      {error ? <View style={{marginTop: 12}}><Banner tone="danger" title={error} /></View> : null}
    </Screen>
  );
}

export function SubscribeScreen({navigation, route}: MainScreenProps<'Subscribe'>): React.JSX.Element {
  const {api} = useApp();
  const confirm = useConfirm();
  const toast = useToast();
  const [plan, setPlan] = useState<PlanItem | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.plan(route.params.planId).then(setPlan).catch(e => setError(errorText(e)));
  }, [api, route.params.planId]);
  if (!plan) {
    return <Screen title="Subscribe" onBack={() => navigation.goBack()}>
      {error ? <EmptyState icon="refresh" title="Plan unavailable" message={error} /> : <SkeletonList rows={3} />}</Screen>;
  }
  const price = `${formatMinor(plan.amount, plan.currency)} every ${plan.every}`;
  return (
    <Screen title="Subscribe" onBack={() => navigation.goBack()} footer={(
      <Button title={plan.trial_days ? `Start ${plan.trial_days}-day free trial` : `Subscribe for ${formatMinor(plan.amount,
        plan.currency)}`} size="lg" icon="lock" loading={busy} onPress={async () => {
        setBusy(true);
        setError(null);
        try {
          await api.withStepUp(confirm({title: `Allow ${plan.merchant.name} to charge`, amount: plan.amount,
            currency: plan.currency, subtitle: `every ${plan.every} until you cancel`}), tok => api.subscribe(plan.id, tok));
          toast({tone: 'success', title: `Subscribed to ${plan.name}`});
          navigation.replace('Subscriptions');
        } catch (e) {
          setError(errorText(e));
          setBusy(false);
        }
      }} />
    )}>
      <MerchantHeader name={plan.merchant.name} code={plan.merchant.short_code} />
      <Card style={{alignItems: 'center'}}>
        <Text variant="subhead">{plan.name}</Text>
        <Text variant="title" style={{marginTop: 6}}>{price}</Text>
        {plan.trial_days ? <Pill label={`${plan.trial_days} days free`} tone="success" /> : null}
        {plan.description ? <Text variant="callout" tone="muted" center style={{marginTop: 6}}>{plan.description}</Text> : null}
      </Card>
      <View style={{marginTop: 16}}>
        <Banner tone="info" icon="shield" title="You approve once with your PIN"
                message={`Bilyon will charge ${price}. Cancel any time under Profile, Subscriptions. You keep access until the period ends.`} />
      </View>
      {error ? <View style={{marginTop: 12}}><Banner tone="danger" title={error} /></View> : null}
    </Screen>
  );
}

const SUB_TONE = {active: 'success', trialing: 'primary', past_due: 'danger', canceled: 'neutral'} as const;

export function SubscriptionsScreen({navigation}: MainScreenProps<'Subscriptions'>): React.JSX.Element {
  const {api} = useApp();
  const toast = useToast();
  const [items, setItems] = useState<SubscriptionItem[] | null>(null);
  const load = useCallback(async () => setItems((await api.mySubscriptions()).items), [api]);
  useEffect(() => {
    void load().catch(() => setItems([]));
  }, [load]);
  const active = (items ?? []).filter(s => s.status !== 'canceled');
  const past = (items ?? []).filter(s => s.status === 'canceled');
  return (
    <Screen title="Subscriptions" onBack={() => navigation.goBack()}>
      {items === null ? <SkeletonList rows={3} /> : items.length === 0 ? (
        <EmptyState icon="refresh" title="No subscriptions" message="When you subscribe to a business, you can manage it here." />
      ) : null}
      {active.map(s => (
        <Card key={s.id} style={{marginBottom: 12}}>
          <Row gap={12}>
            <Avatar name={s.plan.merchant.name} size={44} />
            <View style={{flex: 1}}>
              <Text variant="subhead">{s.plan.name}</Text>
              <Text variant="caption" tone="muted">{s.plan.merchant.name}, {formatMinor(s.plan.amount, s.plan.currency)} every {s.plan.every}</Text>
            </View>
            <Pill label={s.cancel_at_period_end ? 'Ending' : s.status.replace('_', ' ')} tone={SUB_TONE[s.status]} />
          </Row>
          <Text variant="caption" tone={s.status === 'past_due' ? 'danger' : 'muted'} style={{marginTop: 10}}>
            {s.status === 'past_due' ? `Payment failed. We'll retry ${s.next_retry_at ? dateLabel(s.next_retry_at) : 'soon'}; top up your wallet.`
              : s.cancel_at_period_end ? `Ends ${dateLabel(s.current_period_end)}`
                : `Renews ${dateLabel(s.current_period_end)}`}
          </Text>
          {!s.cancel_at_period_end ? (
            <Button title="Cancel subscription" kind="ghost" size="md" style={{marginTop: 8, alignSelf: 'flex-start'}}
                    onPress={async () => {
                      try {
                        await api.cancelSubscription(s.id);
                        toast({tone: 'info', title: 'Subscription will end at the end of this period'});
                        await load();
                      } catch (e) {
                        toast({tone: 'danger', title: errorText(e)});
                      }
                    }} />
          ) : null}
        </Card>
      ))}
      {past.length ? (
        <Section title="Ended">
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {past.map((s, i) => (
              <View key={s.id}>{i ? <Divider /> : null}
                <ListItem title={s.plan.name} subtitle={`${s.plan.merchant.name} ended ${s.canceled_at ? dateLabel(s.canceled_at) : ''}`} />
              </View>
            ))}
          </Card>
        </Section>
      ) : null}
    </Screen>
  );
}
