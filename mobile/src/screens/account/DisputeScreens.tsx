/** Payments I made to businesses, and disputing one (like PayPal's Resolution Center). */
import React, {useCallback, useEffect, useState} from 'react';
import {RefreshControl, View} from 'react-native';
import type {DisputeItem, DisputeStatus, MerchantPaymentItem} from '../../api/client';
import {dateLabel} from '../../lib/format';
import {formatMinor, parseMajor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {
  Avatar, Banner, Button, Card, Chip, Divider, EmptyState, ListItem, Pill, Row, Screen, Section, SkeletonList, Text,
  TextField,
} from '../../ui/components';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';
import {Detail} from '../merchant/CheckoutScreen';

const STATUS: Record<DisputeStatus, {label: string; tone: 'warning' | 'primary' | 'success' | 'neutral' | 'danger'}> = {
  needs_response: {label: 'Waiting for business', tone: 'warning'},
  under_review: {label: 'Bilyon reviewing', tone: 'primary'},
  lost: {label: 'Refunded to you', tone: 'success'},
  won: {label: 'Closed', tone: 'neutral'},
  withdrawn: {label: 'Withdrawn', tone: 'neutral'},
};

const day = (iso: string | null) => (iso ? dateLabel(iso) : '');

export function BusinessPaymentsScreen({navigation}: MainScreenProps<'BusinessPayments'>): React.JSX.Element {
  const {api, onEvent} = useApp();
  const toast = useToast();
  const [data, setData] = useState<{items: MerchantPaymentItem[]; reasons: {code: string; label: string}[]} | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const load = useCallback(async () => setData(await api.myMerchantPayments()), [api]);
  useEffect(() => {
    void load().catch(e => toast({tone: 'danger', title: errorText(e)}));
  }, [load, toast]);
  useEffect(() => onEvent(e => {
    if (e.event.startsWith('dispute.') || e.event === 'refund.received' || e.event === 'resync') {
      void load();
    }
  }), [onEvent, load]);
  return (
    <Screen title="Payments to businesses" subtitle="Receipts, and help if something went wrong"
            onBack={() => navigation.goBack()}
            refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => {
              setRefreshing(true);
              await load().finally(() => setRefreshing(false));
            }} />}>
      {!data ? <SkeletonList rows={5} /> : data.items.length === 0 ? (
        <EmptyState icon="store" title="No business payments yet"
                    message="When you pay a shop, invoice or checkout with Bilyon, it shows up here." />
      ) : (
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {data.items.map((p, i) => (
            <View key={p.id}>
              {i ? <Divider /> : null}
              <ListItem left={<Avatar name={p.merchant} size={40} />} title={p.merchant}
                        subtitle={`${p.title || p.ref_id}, ${day(p.paid_at)}`}
                        value={formatMinor(p.amount, p.currency)}
                        right={p.dispute ? <Pill label={STATUS[p.dispute.status].label}
                                                 tone={STATUS[p.dispute.status].tone} />
                          : p.amount_refunded ? <Pill label="Refunded" tone="neutral" /> : undefined}
                        onPress={() => {
                          if (p.dispute) {
                            navigation.navigate('DisputeDetail', {id: p.dispute.id});
                          } else if (p.disputable) {
                            navigation.navigate('NewDispute', {payment: p, reasons: data.reasons});
                          } else {
                            toast({tone: 'info', title: 'This payment can no longer be disputed'});
                          }
                        }} />
            </View>
          ))}
        </Card>
      )}
      <Text variant="caption" tone="faint" center style={{marginTop: 14}}>
        Tap a payment to report a problem. Try contacting the business first; most issues are solved that way.
      </Text>
    </Screen>
  );
}

export function NewDisputeScreen({navigation, route}: MainScreenProps<'NewDispute'>): React.JSX.Element {
  const {api} = useApp();
  const toast = useToast();
  const {payment: p, reasons} = route.params;
  const max = p.amount - p.amount_refunded;
  const [reason, setReason] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const [partial, setPartial] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  let amount: number | undefined;
  let amountError: string | undefined;
  if (partial.trim()) {
    try {
      amount = parseMajor(partial, p.currency);
      if (amount <= 0 || amount > max) {
        amountError = `Up to ${formatMinor(max, p.currency)}`;
      }
    } catch {
      amountError = 'Enter an amount';
    }
  }
  return (
    <Screen title="Report a problem" subtitle={`${p.merchant}, ${formatMinor(p.amount, p.currency)}`}
            onBack={() => navigation.goBack()} footer={(
      <Button title="Open dispute" loading={busy} disabled={!reason || note.trim().length < 10 || !!amountError}
              onPress={async () => {
                setBusy(true);
                setError(null);
                try {
                  const d = await api.openDispute({payment_id: p.id, reason: reason as string, note: note.trim(),
                    ...(amount ? {amount} : {})});
                  toast({tone: 'success', title: `Dispute ${d.number} opened`});
                  navigation.replace('DisputeDetail', {id: d.id});
                } catch (e) {
                  setError(errorText(e));
                } finally {
                  setBusy(false);
                }
              }} />
    )}>
      <Section title="What went wrong?" style={{marginTop: 4}}>
        <Row gap={8} wrap>
          {reasons.map(r => <Chip key={r.code} label={r.label} active={reason === r.code} onPress={() => setReason(r.code)} />)}
        </Row>
      </Section>
      <Section title="Tell us more">
        <TextField label="What happened, and what you'd like" value={note} onChangeText={setNote} multiline
                   numberOfLines={4} maxLength={1000} accessibilityLabel="Dispute details"
                   placeholder="I ordered on Monday and nothing arrived. The shop stopped answering calls." />
        <TextField label={`Amount (leave empty for the full ${formatMinor(max, p.currency)})`} value={partial}
                   onChangeText={setPartial} keyboardType="decimal-pad" error={amountError}
                   accessibilityLabel="Disputed amount" />
      </Section>
      <Banner tone="info" icon="shield" title="What happens next"
              message={`${p.merchant} has 7 days to respond. The amount is held from their balance meanwhile. ` +
                'If they agree or don\'t answer, you get the money back; otherwise Bilyon reviews both sides.'} />
      {error ? <View style={{marginTop: 12}}><Banner tone="danger" title={error} /></View> : null}
    </Screen>
  );
}

export function DisputeDetailScreen({navigation, route}: MainScreenProps<'DisputeDetail'>): React.JSX.Element {
  const {api, onEvent, refresh} = useApp();
  const toast = useToast();
  const [d, setD] = useState<DisputeItem | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => setD(await api.dispute(route.params.id)), [api, route.params.id]);
  useEffect(() => {
    void load().catch(e => toast({tone: 'danger', title: errorText(e)}));
  }, [load, toast]);
  useEffect(() => onEvent(e => {
    if (e.event === 'dispute.updated' || e.event === 'dispute.resolved' || e.event === 'resync') {
      void load();
      void refresh();
    }
  }), [onEvent, load, refresh]);
  if (!d) {
    return <Screen title="Dispute" onBack={() => navigation.goBack()}><SkeletonList rows={4} /></Screen>;
  }
  const st = STATUS[d.status];
  const open = d.status === 'needs_response' || d.status === 'under_review';
  const steps = [
    {title: 'You opened the dispute', sub: day(d.created_at), done: true},
    {title: d.merchant_response ? `${d.merchant.name} responded` : `Waiting for ${d.merchant.name}`,
      sub: d.merchant_response ? day(d.responded_at) : `They have until ${day(d.respond_by)}`,
      done: !!d.merchant_response || !open},
    {title: open ? 'Decision' : st.label, sub: d.resolution_note ?? (open ? 'Usually within 5 business days' : ''),
      done: !open},
  ];
  return (
    <Screen title={d.number} subtitle={d.merchant.name} onBack={() => navigation.goBack()} footer={open ? (
      <Button title="Withdraw dispute" kind="ghost" loading={busy} onPress={async () => {
        setBusy(true);
        try {
          setD(await api.withdrawDispute(d.id));
          toast({tone: 'success', title: 'Dispute withdrawn'});
        } catch (e) {
          toast({tone: 'danger', title: errorText(e)});
        } finally {
          setBusy(false);
        }
      }} />
    ) : undefined}>
      <Card style={{alignItems: 'center', paddingVertical: 22}}>
        <Text variant="display">{formatMinor(d.amount, d.currency)}</Text>
        <Text variant="callout" tone="muted" style={{marginBottom: 10}}>{d.reason_label}</Text>
        <Pill label={st.label} tone={st.tone} />
      </Card>
      {d.status === 'lost' ? <View style={{marginTop: 12}}>
        <Banner tone="success" icon="check" title={`${formatMinor(d.amount, d.currency)} is back in your wallet`} />
      </View> : null}
      <Section title="Progress">
        <Card>
          {steps.map((s, i) => (
            <View key={s.title} style={{flexDirection: 'row', gap: 12, paddingVertical: 8}} testID={`dispute-step-${i}`}>
              <View style={{width: 12, height: 12, borderRadius: 6, marginTop: 4,
                backgroundColor: s.done ? '#16A34A' : '#CBD2E1'}} />
              <View style={{flex: 1}}>
                <Text variant="callout" style={{fontWeight: '600'}}>{s.title}</Text>
                {s.sub ? <Text variant="caption" tone="muted">{s.sub}</Text> : null}
              </View>
            </View>
          ))}
        </Card>
      </Section>
      <Section title="Details">
        <Card>
          <Detail label="Payment" value={`${d.payment.ref_id}, ${day(d.payment.paid_at)}`} mono />
          <Divider />
          <Detail label="You said" value={d.customer_note} />
          {d.merchant_response ? <><Divider /><Detail label="Business said" value={d.merchant_response} /></> : null}
        </Card>
      </Section>
    </Screen>
  );
}
