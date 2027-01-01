import React, {useCallback, useEffect, useRef, useState} from 'react';
import {View} from 'react-native';
import {MerchantPayment} from '../../api/client';
import {uuidv4} from '../../lib/bytes';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Avatar, Banner, Button, Card, Divider, EmptyState, Pill, Row, Screen, SkeletonList, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

function useCountdown(iso?: string): number {
  const [left, setLeft] = useState(0);
  useEffect(() => {
    if (!iso) {
      return;
    }
    const at = new Date(iso).getTime();
    const tick = () => setLeft(Math.max(0, Math.round((at - Date.now()) / 1000)));
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [iso]);
  return left;
}

/** A merchant asked you to pay: from a push to your phone, a scanned QR or a bilyon://checkout link. */
export function CheckoutScreen({navigation, route}: MainScreenProps<'Checkout'>): React.JSX.Element {
  const t = useTheme();
  const toast = useToast();
  const {api, onEvent} = useApp();
  const confirm = useConfirm();
  const [p, setP] = useState<MerchantPayment | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<'pay' | 'decline' | null>(null);
  const key = useRef(uuidv4());
  const left = useCountdown(p?.expires_at);

  const load = useCallback(async () => {
    try {
      setP(await api.checkout(route.params.id));
    } catch (e) {
      setError(errorText(e));
    }
  }, [api, route.params.id]);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'payment.updated' && e.data.payment_id === route.params.id) {
      void load();
    }
  }), [onEvent, load, route.params.id]);

  const held = p?.capture === 'manual';

  async function approve(): Promise<void> {
    if (!p) {
      return;
    }
    setBusy('pay');
    try {
      const paid = await api.withStepUp(confirm({title: held ? `Set aside for ${p.merchant.name}` : `Pay ${p.merchant.name}`, amount: p.amount,
        currency: p.currency, avatar: p.merchant.name, subtitle: p.title || `Ref ${p.ref_id}`}),
      tok => api.confirmCheckout(p.id, key.current, tok));
      navigation.replace('Receipt', {payment: paid});
    } catch (e) {
      toast({tone: 'danger', title: errorText(e)});
      setBusy(null);
      void load();
    }
  }

  async function decline(): Promise<void> {
    if (!p) {
      return;
    }
    setBusy('decline');
    try {
      await api.declineCheckout(p.id);
      toast({tone: 'info', title: 'Payment declined', message: `${p.merchant.name} has been told.`});
      navigation.goBack();
    } catch (e) {
      toast({tone: 'danger', title: errorText(e)});
      setBusy(null);
    }
  }

  if (error) {
    return (
      <Screen title="Payment" onBack={() => navigation.goBack()}>
        <EmptyState icon="alert" title="Can't open this payment" message={error} action="Close"
                    onAction={() => navigation.goBack()} />
      </Screen>
    );
  }
  if (!p) {
    return <Screen title="Payment" onBack={() => navigation.goBack()}><SkeletonList rows={4} /></Screen>;
  }

  const pending = p.status === 'pending' && left > 0;
  return (
    <Screen title="Payment request" onBack={() => navigation.goBack()} footer={pending ? (
      <View style={{gap: 10}}>
        <Button title={`${held ? 'Set aside' : 'Pay'} ${formatMinor(p.amount, p.currency)}`} size="lg" onPress={approve}
                loading={busy === 'pay'} disabled={busy !== null} icon="lock" />
        {p.channel === 'push' ? (
          <Button title="Decline" kind="ghost" onPress={decline} loading={busy === 'decline'} disabled={busy !== null} />
        ) : null}
      </View>
    ) : (
      <Button title="Close" kind="secondary" onPress={() => navigation.goBack()} />
    )}>
      <View style={{alignItems: 'center', marginTop: 10}}>
        <Avatar name={p.merchant.name} size={68} />
        <Row gap={6} style={{marginTop: 12}}>
          <Text variant="headline">{p.merchant.name}</Text>
          {p.merchant.verified ? <Icon name="check" size={18} color={t.c.success} strokeWidth={2.6} /> : null}
        </Row>
        <Text variant="caption" tone="muted">Till {p.merchant.short_code}</Text>
        <Text variant="display" style={{marginTop: 18}} testID="checkout-amount">
          {formatMinor(p.amount, p.currency)}
        </Text>
        {p.title ? <Text variant="callout" tone="muted" style={{marginTop: 2}}>{p.title}</Text> : null}
        <View style={{marginTop: 12}}>
          {pending ? <Pill label={`Expires in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`}
                           icon="clock" tone={left < 60 ? 'warning' : 'neutral'} />
            : <Pill label={{succeeded: 'Paid', authorized: 'Set aside', pending: 'Expired', expired: 'Expired', failed: 'Declined',
              cancelled: 'Cancelled'}[p.status]} tone={p.status === 'succeeded' || p.status === 'authorized' ? 'success' : 'danger'} />}
        </View>
      </View>
      <Card style={{marginTop: 24}}>
        <Detail label="Reference" value={p.ref_id} />
        <Divider />
        <Detail label="Order" value={p.tx_ref} />
        {p.description ? (<><Divider /><Detail label="Details" value={p.description} /></>) : null}
        <Divider />
        <Detail label="Fee" value="Free" />
      </Card>
      {pending ? (
        <View style={{marginTop: 16}}>
          {held ? (
            <Banner tone="info" icon="clock" title="They charge you later"
                    message={`${p.merchant.name} can take up to this amount within a week. Whatever they don't take comes back to you by itself.`} />
          ) : (
            <Banner tone="info" icon="shield" title="Only pay if you're buying from this shop"
                    message="Bilyon staff will never ask you to approve a payment." />
          )}
        </View>
      ) : null}
    </Screen>
  );
}

export function Detail({label, value, mono}: {label: string; value: string; mono?: boolean}): React.JSX.Element {
  return (
    <Row style={{justifyContent: 'space-between', paddingVertical: 10}} gap={16}>
      <Text variant="callout" tone="muted">{label}</Text>
      <Text variant={mono ? 'mono' : 'callout'} selectable numberOfLines={2}
            style={{flexShrink: 1, textAlign: 'right', fontWeight: '600'}}>{value}</Text>
    </Row>
  );
}
