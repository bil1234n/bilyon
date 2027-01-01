import React, {useCallback, useEffect, useRef, useState} from 'react';
import {RefreshControl, Share, View} from 'react-native';
import Svg, {Rect} from 'react-native-svg';
import {useFocusEffect} from '@react-navigation/native';
import type {BusinessItem, MerchantDashboard, MerchantPayment} from '../../api/client';
import {payerIcon, relativeTime} from '../../lib/format';
import {formatMinor, formatShort} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {
  Avatar, Banner, Button, Card, Chip, Divider, EmptyState, HeroCard, IconButton, ListItem, Row, Screen, Section, Sheet,
  SkeletonList, Text, TextField,
} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {QRCode} from '../../ui/QRCode';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

const CATEGORIES: {value: string; label: string}[] = [
  {value: 'retail', label: 'Shop'}, {value: 'food', label: 'Food & drink'}, {value: 'transport', label: 'Transport'},
  {value: 'services', label: 'Services'}, {value: 'online', label: 'Online'}, {value: 'utilities', label: 'Utilities'},
  {value: 'other', label: 'Other'},
];

export const STATUS_TONE: Record<string, 'success' | 'warning' | 'danger' | 'neutral'> = {
  succeeded: 'success', authorized: 'warning', pending: 'warning', failed: 'danger', cancelled: 'neutral', expired: 'neutral',
};

function Bars({data, currency}: {data: MerchantDashboard['last_7_days']; currency: string}): React.JSX.Element {
  const t = useTheme();
  const max = Math.max(1, ...data.map(d => d.volume));
  const W = 300;
  const H = 110;
  const bw = 26;
  const gap = (W - bw * data.length) / (data.length - 1);
  return (
    <View accessibilityLabel={`Sales for the last 7 days, today ${formatMinor(data.at(-1)?.volume ?? 0, currency)}`}>
      <Svg width="100%" height={H} viewBox={`0 0 ${W} ${H}`}>
        {data.map((d, i) => {
          const h = Math.max(4, (d.volume / max) * (H - 6));
          return <Rect key={d.date} x={i * (bw + gap)} y={H - h} width={bw} height={h} rx={7}
                       fill={i === data.length - 1 ? t.c.primary : t.c.primarySoft} />;
        })}
      </Svg>
      <Row style={{justifyContent: 'space-between', marginTop: 6}}>
        {data.map((d, i) => (
          <Text key={d.date} variant="caption" tone={i === data.length - 1 ? 'primary' : 'faint'}
                style={{width: 32, textAlign: 'center'}}>
            {new Date(`${d.date}T12:00:00`).toLocaleDateString(undefined, {weekday: 'narrow'})}
          </Text>
        ))}
      </Row>
    </View>
  );
}

function CreateBusiness({onCreated}: {onCreated(d: MerchantDashboard): void}): React.JSX.Element {
  const {api} = useApp();
  const [name, setName] = useState('');
  const [category, setCategory] = useState('retail');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <View>
      <HeroCard seed="shop">
        <Icon name="store" size={32} color="#FFCB05" />
        <Text variant="title" color="#FFFFFF" style={{marginTop: 14}}>Get paid with Bilyon</Text>
        <Text variant="callout" color="#B5CCC1" style={{marginTop: 6}}>
          Customers touch their phone to yours, scan your code or type your till number. Your phone turns yellow and says
          the amount out loud when the money is in.
        </Text>
      </HeroCard>
      <Section title="Your business">
        <TextField label="Business name" value={name} onChangeText={setName} placeholder="Abebe's Coffee"
                   maxLength={80} icon="store" accessibilityLabel="Business name" />
        <Text variant="caption" tone="muted" style={{marginBottom: 8}}>Category</Text>
        <Row gap={8} wrap>
          {CATEGORIES.map(c => <Chip key={c.value} label={c.label} active={category === c.value}
                                     onPress={() => setCategory(c.value)} />)}
        </Row>
        {error ? <View style={{marginTop: 14}}><Banner tone="danger" title={error} /></View> : null}
        <Button title="Open business account" style={{marginTop: 20}} loading={busy}
                disabled={name.trim().length < 2} onPress={async () => {
                  setBusy(true);
                  setError(null);
                  try {
                    onCreated(await api.createMerchant(name.trim(), category));
                  } catch (e) {
                    setError(errorText(e));
                  } finally {
                    setBusy(false);
                  }
                }} />
        <Text variant="caption" tone="faint" center style={{marginTop: 12}}>
          No monthly fee. 1.5% of each sale, and the money is in your balance at once.
        </Text>
      </Section>
    </View>
  );
}

export function BusinessScreen({navigation, route}: MainScreenProps<'Business'>): React.JSX.Element {
  const t = useTheme();
  const toast = useToast();
  const {api, onEvent, refresh} = useApp();
  const [shops, setShops] = useState<BusinessItem[] | null>(null);
  const [shop, setShop] = useState<BusinessItem | null>(null);
  const [dash, setDash] = useState<MerchantDashboard | null>(null);
  const [payments, setPayments] = useState<MerchantPayment[]>([]);
  const [refreshing, setRefreshing] = useState(false);
  const [showQr, setShowQr] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const [paying, setPaying] = useState(false);
  const reloadTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const wanted = route.params?.id;

  const load = useCallback(async (which?: BusinessItem) => {
    try {
      const items = (await api.businesses()).items;
      setShops(items);
      const b = which ?? items.find(x => x.id === wanted) ?? items[0] ?? null;
      setShop(b);
      if (b) {
        const [d, p] = await Promise.all([api.merchantDashboard(b.id), api.merchantPayments({limit: 20}, b.id)]);
        setDash(d);
        setPayments(p.items);
      }
    } catch (e) {
      toast({tone: 'danger', title: 'Couldn\'t load your business', message: errorText(e)});
    }
  }, [api, toast, wanted]);
  useFocusEffect(useCallback(() => {
    void load();
  }, [load]));

  useEffect(() => onEvent(e => {
    if (e.event === 'merchant.payment_received' && e.data.merchant_id === shop?.id) {
      if (reloadTimer.current) {
        clearTimeout(reloadTimer.current);
      }
      reloadTimer.current = setTimeout(() => void load(shop ?? undefined), 300);
    }
  }), [onEvent, load, shop]);

  if (shops === null || (shop && !dash)) {
    return <Screen title="Business" onBack={() => navigation.goBack()}><SkeletonList rows={5} /></Screen>;
  }
  if (!shop || !dash) {
    return (
      <Screen title="Business" onBack={() => navigation.goBack()}>
        <CreateBusiness onCreated={d => {
          toast({tone: 'success', title: `${d.merchant.name} is ready`, message: `Your till number is ${d.merchant.short_code}`});
          void load();
        }} />
      </Screen>
    );
  }

  const cur = dash.currency;
  const bal = dash.balances.find(b => b.currency === cur)?.balance ?? 0;
  const can = (perm: string): boolean => shop.can.includes(perm);
  const owner = shop.role === 'owner';
  return (
    <Screen title={dash.merchant.name} subtitle={owner ? `Till ${dash.merchant.short_code}` : `${shop.role_label}, till ${dash.merchant.short_code}`}
            onBack={() => navigation.goBack()} right={(
              <Row gap={8}>
                {shops.length > 1 ? <IconButton icon="swap" label="Change business" onPress={() => setChoosing(true)} /> : null}
                {owner ? <IconButton icon="code" label="Developer settings" onPress={() => navigation.navigate('BusinessDeveloper')} /> : null}
              </Row>
            )} refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => {
              setRefreshing(true);
              await load(shop);
              setRefreshing(false);
            }} />}>
      <HeroCard seed={dash.merchant.name}>
        <Text variant="callout" color={t.c.onHeroMuted}>In the shop's balance</Text>
        <Text variant="money" color={t.c.onHero} style={{marginTop: 2}} testID="business-balance">{formatMinor(bal, cur)}</Text>
        <Text variant="callout" color={t.c.onHeroMuted} style={{marginTop: 4}} testID="business-today">
          {dash.today.count ? `${dash.today.count} ${dash.today.count === 1 ? 'sale' : 'sales'} today, ${formatShort(dash.today.volume, cur)}`
            : 'No sales yet today'}
        </Text>
        {can('accept') || owner ? (
          <Button title="New sale" icon="plus" tone="hero" style={{marginTop: 18}} testID="new-sale"
                  onPress={() => navigation.navigate('Sale', {business: shop.id, name: shop.name, verified: shop.verified})} />
        ) : null}
        {owner && bal > 0 ? (
          <Button title="Move it to my wallet" kind="ghost" tone="hero" size="md" style={{marginTop: 10}} loading={paying}
                  onPress={async () => {
                    setPaying(true);
                    try {
                      await api.merchantPayout(bal, cur);
                      toast({tone: 'success', title: `${formatMinor(bal, cur)} moved to your wallet`});
                      await Promise.all([load(shop), refresh()]);
                    } catch (e) {
                      toast({tone: 'danger', title: errorText(e)});
                    } finally {
                      setPaying(false);
                    }
                  }} />
        ) : null}
      </HeroCard>
      {owner && dash.lists_to_approve ? (
        <Card padded={false} style={{paddingHorizontal: 16, marginTop: 12}}>
          <ListItem title={dash.lists_to_approve === 1 ? 'A payout is waiting for you' : `${dash.lists_to_approve} payouts are waiting for you`}
                    subtitle="Check who gets what, then approve it here." left={<Avatar name="pay" icon="send" />} chevron
                    testID="lists-to-approve" onPress={() => navigation.navigate('BulkPayout', {})} />
        </Card>
      ) : null}
      {shop.verified || !owner ? null : (
        <Card padded={false} style={{paddingHorizontal: 16, marginTop: 12}}>
          <ListItem title="Get the green tick" subtitle="Send your trade licence once. Then customers can also pay on your phone when theirs is off."
                    left={<Avatar name="check" icon="shield" />} chevron testID="business-check"
                    onPress={() => navigation.navigate('BusinessCheck', {id: shop.id, name: shop.name})} />
        </Card>
      )}

      <Section title="Last 7 days">
        <Card><Bars data={dash.last_7_days} currency={cur} /></Card>
      </Section>

      <Section title="Your till">
        <Card onPress={() => setShowQr(true)} style={{flexDirection: 'row', alignItems: 'center', gap: 16}}>
          <View style={{padding: 6, backgroundColor: '#FFFFFF', borderRadius: 12}}>
            <QRCode value={dash.merchant.qr_payload} size={72} />
          </View>
          <View style={{flex: 1}}>
            <Text variant="caption" tone="muted">Customers pay this number</Text>
            <Text variant="money" style={{fontSize: 30, lineHeight: 38, letterSpacing: 0}} testID="till-code">
              {dash.merchant.short_code}
            </Text>
            <Text variant="callout" tone="primary">Show or share my code</Text>
          </View>
        </Card>
      </Section>

      <Section title="Latest payments">
        {payments.length === 0 ? (
          <EmptyState icon="receipt" title="No payments yet"
                      message={`Tap New sale, or let customers pay till ${dash.merchant.short_code}.`} />
        ) : (
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {payments.map((p, i) => (
              <View key={p.id}>
                {i ? <Divider inset={56} /> : null}
                <ListItem title={p.customer?.name ?? p.payer ?? (p.title || p.tx_ref)} testID="business-payment"
                          subtitle={`${relativeTime(p.created_at)}, ${(p.customer ?? p.payer) && p.title ? p.title : p.ref_id}`}
                          left={<Avatar name={p.customer?.name ?? p.method} icon={payerIcon(p)} />}
                          right={(
                            <View style={{alignItems: 'flex-end'}}>
                              <Text variant="subhead" tone={p.status === 'succeeded' || p.status === 'authorized' ? undefined : 'muted'}>
                                {formatShort(p.amount, p.currency)}
                              </Text>
                              {p.status !== 'succeeded' || p.amount_refunded ? (
                                <Text variant="caption" tone={p.amount_refunded || p.status !== 'failed' ? 'muted' : 'danger'}>
                                  {p.amount_refunded ? (p.amount_refunded === p.amount ? 'Refunded' : 'Part refunded') : STATUS_WORD[p.status] ?? p.status}
                                </Text>
                              ) : null}
                            </View>
                          )}
                          onPress={() => navigation.navigate('BusinessPayment', {payment: p})} />
              </View>
            ))}
          </Card>
        )}
      </Section>

      <Sheet visible={choosing} onClose={() => setChoosing(false)} title="Which business?">
        {shops.map(b => (
          <ListItem key={b.id} title={b.name} subtitle={b.role_label} left={<Avatar name={b.name} />} chevron={b.id !== shop.id}
                    onPress={() => {
                      setChoosing(false);
                      setDash(null);
                      void load(b);
                    }} />
        ))}
      </Sheet>
      <Sheet visible={showQr} onClose={() => setShowQr(false)} title="Scan to pay">
        <View style={{alignItems: 'center', gap: 12}}>
          <View style={{padding: 16, backgroundColor: '#FFFFFF', borderRadius: 20, borderWidth: 1, borderColor: t.c.border}}>
            <QRCode value={dash.merchant.qr_payload} size={220} />
          </View>
          <Text variant="headline">{dash.merchant.name}</Text>
          <Text variant="money" style={{letterSpacing: 0}}>{dash.merchant.short_code}</Text>
          <Button title="Share till number" kind="secondary" icon="share" style={{alignSelf: 'stretch'}}
                  onPress={() => Share.share({message: `Pay ${dash.merchant.name} on Bilyon: till ${dash.merchant.short_code}\n${dash.merchant.qr_payload}`})} />
        </View>
      </Sheet>
    </Screen>
  );
}

export const STATUS_WORD: Record<string, string> = {succeeded: 'Paid', authorized: 'To charge', pending: 'Waiting', failed: 'Failed', cancelled: 'Cancelled',
  expired: 'Ran out'};
