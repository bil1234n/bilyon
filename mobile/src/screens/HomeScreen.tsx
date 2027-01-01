import {useFocusEffect, useIsFocused, useNavigation} from '@react-navigation/native';
import type {NativeStackNavigationProp} from '@react-navigation/native-stack';
import React, {useCallback, useEffect, useMemo, useState} from 'react';
import {Pressable, RefreshControl, ScrollView, StatusBar, useWindowDimensions, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import type {Counterparty, HistoryItem, MerchantPayment, PaymentRequestItem} from '../api/client';
import {config} from '../config';
import {uuidv4} from '../lib/bytes';
import {biometricName} from '../lib/biometrics';
import {firstName, kindMeta, relativeTime, txSubtitle, txTitle} from '../lib/format';
import {currencySymbol, formatMinor, formatShort} from '../lib/money';
import type {MainStackParams} from '../navigation/types';
import {useApp} from '../state/AppContext';
import {useConfirm} from '../state/ConfirmContext';
import {Coin} from '../ui/Coin';
import {
  Avatar, Banner, Button, Card, Divider, EmptyState, IconButton, ListItem, QuickAction, Row, Section, Sheet,
  SkeletonList, Text,
} from '../ui/components';
import {Icon, IconName} from '../ui/Icon';
import {useTheme} from '../ui/theme';
import {useToast} from '../ui/Toast';
import {Hem} from '../ui/Weave';
import {errorText} from './errors';

type Nav = NativeStackNavigationProp<MainStackParams>;
const HIDE_KEY = 'bilyon.hide_balance';
const BIO_KEY = 'bilyon.bio_offered';

/** Amount split so the cents can be set smaller than the birr. */
function balanceParts(minor: number, currency: string): {sign: string; whole: string; cents: string} {
  const text = formatMinor(Math.abs(minor), currency).replace(currencySymbol(currency), '').replace(currency, '').trim();
  const [whole = '0', cents] = text.split('.');
  return {sign: minor < 0 ? '-' : '', whole, cents: cents ? `.${cents}` : ''};
}

export function HomeScreen(): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  const {width} = useWindowDimensions();
  const focused = useIsFocused();
  const nav = useNavigation<Nav>();
  const toast = useToast();
  const {api, kv, me, refresh, session, onEvent, pendingRequests, refreshRequests, hardware, pinDevice, signals,
    setBiometrics} = useApp();
  const confirm = useConfirm();
  const [recent, setRecent] = useState<HistoryItem[] | null>(null);
  const [people, setPeople] = useState<Counterparty[]>([]);
  const [incoming, setIncoming] = useState<PaymentRequestItem[]>([]);
  const [prompts, setPrompts] = useState<MerchantPayment[]>([]);
  const [unread, setUnread] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [ccy, setCcy] = useState(config.defaultCurrency);
  const [hidden, setHidden] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [more, setMore] = useState(false);

  const [bioAsked, setBioAsked] = useState(true);
  const bio = biometricName(signals);
  const offerBio = !bioAsked && !!me?.user.has_pin && !!pinDevice && !pinDevice.biometrics && signals?.biometrics !== 'none';

  useEffect(() => {
    void kv.getItem(HIDE_KEY).then(v => setHidden(v === '1'));
    void kv.getItem(BIO_KEY).then(v => setBioAsked(v === '1'));
  }, [kv]);

  const load = useCallback(async () => {
    try {
      const [, h, r, pr] = await Promise.all([refresh(), api.history({limit: 5, wallet_only: true}),
        api.requests('incoming', 'PENDING'), api.paymentPrompts().catch(() => ({items: []}))]);
      void api.notifications().then(n => setUnread(n.unread ?? 0)).catch(() => undefined);
      void api.recentContacts().then(c => setPeople(c.items ?? [])).catch(() => undefined);
      setRecent(h.items);
      setIncoming(r.items);
      setPrompts(pr.items ?? []);
      void refreshRequests();
    } catch (e) {
      setRecent(prev => prev ?? []);
      toast({tone: 'danger', title: 'Couldn\'t refresh', message: errorText(e)});
    }
  }, [api, refresh, refreshRequests, toast]);

  useFocusEffect(useCallback(() => {
    void load();
  }, [load]));
  useEffect(() => onEvent(e => {
    if (e.event === 'transaction.posted' || e.event === 'request.received' || e.event === 'request.updated'
        || e.event === 'payment.prompt' || e.event === 'payment.updated' || e.event === 'notification.created') {
      void load();
    }
  }), [onEvent, load]);

  const wallets = useMemo(() => (me?.accounts ?? []).filter(a => a.kind === 'USER_WALLET'), [me]);
  const current = wallets.find(w => w.currency === ccy) ?? wallets[0];
  const offline = (me?.accounts ?? []).find(a => a.kind === 'OFFLINE_RESERVE' && a.currency === current?.currency);
  const name = firstName(me?.user.display_name ?? session?.user.display_name ?? '');
  // A wallet that has never held money has no account yet: that's a zero, not a missing balance.
  const shown = current ?? (me ? {balance: 0, currency: config.defaultCurrency} : null);
  const balance = shown ? balanceParts(shown.balance, shown.currency) : null;

  function toggleHidden(): void {
    setHidden(h => {
      void kv.setItem(HIDE_KEY, h ? '0' : '1');
      return !h;
    });
  }

  async function payRequest(r: PaymentRequestItem): Promise<void> {
    try {
      const key = uuidv4();
      await api.withStepUp(confirm({title: `Pay ${r.counterparty.display_name}`, amount: r.amount, currency: r.currency,
        avatar: r.counterparty.display_name}), tok => api.payRequest(r.id, key, tok));
      toast({tone: 'success', title: `Paid @${r.counterparty.handle}`, message: formatMinor(r.amount, r.currency)});
      await load();
    } catch (e) {
      toast({tone: 'danger', title: 'Payment failed', message: errorText(e)});
    }
  }

  const go = (fn: () => void) => () => {
    setMore(false);
    fn();
  };
  const everything: {icon: IconName; label: string; go(): void}[] = [
    ...(me?.user.is_agent ? [{icon: 'cashout' as const, label: 'Agent tools', go: () => nav.navigate('Agent')}] : []),
    {icon: 'store', label: 'Business', go: () => nav.navigate('Business')},
    {icon: 'face', label: 'Let someone pay here', go: () => nav.navigate('PayHere')},
    {icon: 'link', label: 'Receive', go: () => nav.navigate('Receive')},
    {icon: 'people', label: 'Split a bill', go: () => nav.navigate('Split')},
    {icon: 'flick', label: 'Flick to send', go: () => nav.navigate('Flick')},
    {icon: 'swap', label: 'Convert', go: () => nav.navigate('Convert')},
    {icon: 'refresh', label: 'Subscriptions', go: () => nav.navigate('Subscriptions')},
    {icon: 'clock', label: 'Requests', go: () => nav.navigate('Requests')},
    {icon: 'layers', label: 'Mini-apps', go: () => nav.navigate('MiniApps')},
    {icon: 'receipt', label: 'Statements', go: () => nav.navigate('Statements')},
  ];

  return (
    <View style={{flex: 1, backgroundColor: t.c.bg}}>
      {focused ? <StatusBar barStyle="light-content" backgroundColor={t.c.hero} /> : null}
      <ScrollView contentContainerStyle={{paddingBottom: 36}} showsVerticalScrollIndicator={false}
                  refreshControl={<RefreshControl refreshing={refreshing} tintColor={t.c.onHero} progressViewOffset={insets.top}
                    onRefresh={async () => {
                      setRefreshing(true);
                      await load();
                      setRefreshing(false);
                    }} />}>
        <View style={{backgroundColor: t.c.hero, paddingTop: insets.top + 10}}>
          {/* Keeps the cloth green when the page is pulled down past its top. */}
          <View style={{position: 'absolute', left: 0, right: 0, top: -600, height: 600, backgroundColor: t.c.hero}} />
          <Row gap={12} style={{paddingHorizontal: 20}}>
            <Pressable accessibilityLabel="Your profile" accessibilityRole="button"
                       onPress={() => nav.navigate('Tabs', {screen: 'Profile'})}>
              <Avatar name={me?.user.display_name ?? session?.user.handle ?? '?'} size={42} />
            </Pressable>
            <Row gap={5} style={{flex: 1}}>
              <Text variant="subhead" color={t.c.onHeroMuted}>Selam,</Text>
              <Text variant="subhead" color={t.c.onHero} numberOfLines={1} style={{flexShrink: 1}}>
                {name || `@${session?.user.handle}`}</Text>
            </Row>
            <IconButton icon="scan" label="Scan to pay" tone="hero" onPress={() => nav.navigate('Scan')} />
            <IconButton icon="bell" label="Notifications" tone="hero" badge={unread + pendingRequests}
                        onPress={() => nav.navigate('Notifications')} />
          </Row>

          <View style={{paddingHorizontal: 20, paddingTop: 24}}>
            <Pressable onPress={toggleHidden} accessibilityRole="button" hitSlop={6}
                       accessibilityLabel={hidden ? 'Show balance' : 'Hide balance'}
                       style={{flexDirection: 'row', alignItems: 'center', gap: 7, alignSelf: 'flex-start'}}>
              <Text variant="callout" color={t.c.onHeroMuted}>Balance</Text>
              <Icon name={hidden ? 'eyeOff' : 'eye'} size={18} color={t.c.onHeroMuted} />
            </Pressable>
            <View testID="hero-balance" style={{flexDirection: 'row', alignItems: 'flex-end', marginTop: 2, minHeight: 56}}>
              {!balance || !shown ? <Text variant="money" color={t.c.onHeroMuted}>…</Text> : hidden ? (
                <Text variant="money" color={t.c.onHero} style={{letterSpacing: 3}}>••••••</Text>
              ) : (
                <>
                  <Text variant="money" color={t.c.onHeroMuted} style={{fontSize: 21, lineHeight: 30, letterSpacing: -0.3,
                    marginBottom: 7}}>{balance.sign}{currencySymbol(shown.currency)}{'\u00A0'}</Text>
                  <Text variant="money" color={t.c.onHero} style={{fontSize: balance.whole.length > 9 ? 36 : 46,
                    lineHeight: 56, letterSpacing: -1.6}}>{balance.whole}</Text>
                  <Text variant="money" color={t.c.onHeroMuted} style={{fontSize: 21, lineHeight: 30, letterSpacing: -0.3,
                    marginBottom: 7}}>{balance.cents}</Text>
                </>
              )}
            </View>
            {offline && offline.balance > 0 ? (
              <Row gap={7} style={{marginTop: 2}}>
                <Icon name="offline" size={16} color={t.c.primary} />
                <Text variant="callout" color={t.c.onHeroMuted}>
                  {hidden ? '••••' : formatMinor(offline.balance, offline.currency)} ready for offline payments
                </Text>
              </Row>
            ) : null}
            {wallets.length > 1 ? (
              <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{marginTop: 12, marginHorizontal: -20}}
                          contentContainerStyle={{gap: 6, paddingHorizontal: 20}}>
                {wallets.map(w => {
                  const on = w.currency === current?.currency;
                  return (
                    <Pressable key={w.id} onPress={() => setCcy(w.currency)} accessibilityRole="button"
                               accessibilityLabel={`${w.currency} wallet`} accessibilityState={{selected: on}}
                               style={{height: 32, paddingHorizontal: 13, justifyContent: 'center', borderRadius: 16,
                                 backgroundColor: on ? '#FFFFFF' : t.c.heroRaised}}>
                      <Text variant="callout" color={on ? '#0C3A2B' : t.c.onHero}>{w.currency}</Text>
                    </Pressable>
                  );
                })}
              </ScrollView>
            ) : null}
            <Row gap={10} style={{marginTop: 20, marginBottom: 22}}>
              {([['plus', 'Add money', () => nav.navigate('AddMoney')], ['cashout', 'Cash out', () => setLeaving(true)]] as
                [IconName, string, () => void][]).map(([icon, label, onPress]) => (
                <Pressable key={label} onPress={onPress} accessibilityRole="button" accessibilityLabel={label}
                           style={({pressed}) => ({flex: 1, height: 46, borderRadius: 23, flexDirection: 'row', gap: 8,
                             alignItems: 'center', justifyContent: 'center',
                             backgroundColor: pressed ? '#23614C' : t.c.heroRaised})}>
                  <Icon name={icon} size={19} color={t.c.onHero} strokeWidth={2} />
                  <Text variant="callout" color={t.c.onHero} style={{fontFamily: t.face.semibold}}>{label}</Text>
                </Pressable>
              ))}
            </Row>
          </View>
          <Hem seed={session?.user.handle ?? 'bilyon'} width={width} />
        </View>

        <View style={{paddingHorizontal: 20}}>
          <Pressable accessibilityRole="button" accessibilityLabel="Hold phones together to pay"
                     onPress={() => nav.navigate('Tabs', {screen: 'Pay'})}
                     style={({pressed}) => ({marginTop: 20, borderRadius: t.radius.xl, overflow: 'hidden', minHeight: 104,
                       backgroundColor: pressed ? t.c.primaryPressed : t.c.primary, padding: 18, paddingRight: 112,
                       justifyContent: 'center'})}>
            <Text variant="title" color={t.c.onPrimary} style={{fontSize: 21, lineHeight: 26}}>Touch to pay</Text>
            <Text variant="callout" color={t.c.onPrimary} style={{marginTop: 3}}>
              Hold your phone to theirs. No internet needed.
            </Text>
            <View style={{position: 'absolute', right: -34, top: 0, bottom: 0, justifyContent: 'center'}}>
              <Coin size={132} />
            </View>
          </Pressable>

          <View style={{marginTop: 22, gap: 18}}>
            <Row gap={8} style={{alignItems: 'flex-start'}}>
              <QuickAction icon="send" label="Send" onPress={() => nav.navigate('Send')} />
              <QuickAction icon="request" label="Request" onPress={() => nav.navigate('Request')} />
              <QuickAction icon="store" label="Pay a shop" onPress={() => nav.navigate('PayMerchant')} />
              <QuickAction icon="bolt" label="Bills" onPress={() => nav.navigate('Bills')} />
            </Row>
            <Row gap={8} style={{alignItems: 'flex-start'}}>
              <QuickAction icon="phone" label="Airtime" onPress={() => nav.navigate('Bills', {category: 'airtime'})} />
              {me?.user.is_agent ? <QuickAction icon="cashout" label="Agent tools" onPress={() => nav.navigate('Agent')} />
                : <QuickAction icon="people" label="Split a bill" onPress={() => nav.navigate('Split')} />}
              <QuickAction icon="qr" label="My code" onPress={() => nav.navigate('Receive')} />
              <QuickAction icon="grid" label="More" onPress={() => setMore(true)} />
            </Row>
          </View>

          {me?.user.frozen ? (
            <View style={{marginTop: 18}}>
              <Banner tone="danger" icon="lock" title="Your wallet is frozen" message={me.user.frozen_by_me
                ? 'You can still be paid. Unfreeze it under Security when you\'re ready.'
                : 'You can still be paid. Contact Bilyon support to restore payments.'} />
            </View>
          ) : null}

          {offerBio ? (
            <Card style={{marginTop: 18}}>
              <Row gap={14}>
                <Icon name={bio.icon} size={34} color={t.c.accent} />
                <View style={{flex: 1}}>
                  <Text variant="subhead">Use your {bio.word} next time?</Text>
                  <Text variant="caption" tone="muted">Open Bilyon and confirm payments without typing your PIN.</Text>
                </View>
              </Row>
              <Row gap={10} style={{marginTop: 14}}>
                <Button title="Not now" kind="ghost" size="md" style={{flex: 1}} onPress={() => {
                  setBioAsked(true);
                  void kv.setItem(BIO_KEY, '1');
                }} />
                <Button title="Turn on" size="md" style={{flex: 1}} onPress={async () => {
                  try {
                    await setBiometrics(true, confirm({title: `Turn on ${bio.word}`}));
                    toast({tone: 'success', title: `Your ${bio.word} now opens Bilyon`});
                  } catch (e) {
                    if ((e as {code?: string}).code !== 'CONFIRM_CANCELLED') {
                      toast({tone: 'danger', title: errorText(e)});
                    }
                  }
                }} />
              </Row>
            </Card>
          ) : null}

          {prompts.length ? (
            <Section title="Approve payment">
              {prompts.slice(0, 2).map(p => (
                <Card key={p.id} style={{marginBottom: 10}} onPress={() => nav.navigate('Checkout', {id: p.id})}>
                  <Row gap={12}>
                    <Avatar name={p.merchant.name} size={42} />
                    <View style={{flex: 1}}>
                      <Text variant="subhead" numberOfLines={1}>{p.merchant.name}</Text>
                      <Text variant="caption" tone="muted" numberOfLines={1}>
                        {p.title || 'Payment request'}, {relativeTime(p.created_at)}</Text>
                    </View>
                    <Text variant="headline">{formatMinor(p.amount, p.currency)}</Text>
                  </Row>
                </Card>
              ))}
            </Section>
          ) : null}

          {incoming.length ? (
            <Section title="Waiting for you" action="See all" onAction={() => nav.navigate('Requests')}>
              {incoming.slice(0, 2).map(r => (
                <Card key={r.id} style={{marginBottom: 10}}>
                  <Row gap={12}>
                    <Avatar name={r.counterparty.display_name} size={42} />
                    <View style={{flex: 1}}>
                      <Text variant="subhead" numberOfLines={1}>{r.counterparty.display_name} requested</Text>
                      <Text variant="caption" tone="muted" numberOfLines={1}>
                        {r.memo || 'No note'}, {relativeTime(r.created_at)}</Text>
                    </View>
                    <Text variant="headline">{formatMinor(r.amount, r.currency)}</Text>
                  </Row>
                  <Row gap={10} style={{marginTop: 14}}>
                    <Button title="Decline" kind="ghost" size="md" style={{flex: 1}} onPress={async () => {
                      await api.declineRequest(r.id).catch(() => undefined);
                      void load();
                    }} />
                    <Button title="Pay" size="md" style={{flex: 1}} onPress={() => payRequest(r)} />
                  </Row>
                </Card>
              ))}
            </Section>
          ) : null}

          {people.length ? (
            <Section title="Pay again">
              <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{marginHorizontal: -20}}
                          contentContainerStyle={{gap: 6, paddingHorizontal: 20}}>
                {people.slice(0, 10).map(c => (
                  <Pressable key={c.handle} accessibilityRole="button" accessibilityLabel={`Pay ${c.display_name} again`}
                             onPress={() => nav.navigate('Send', {handle: c.handle})}
                             style={{width: 74, alignItems: 'center', gap: 6}}>
                    <Avatar name={c.display_name} size={54} />
                    <Text variant="caption" numberOfLines={1} center>{firstName(c.display_name)}</Text>
                  </Pressable>
                ))}
              </ScrollView>
            </Section>
          ) : null}

          <Section title="Latest" action="See all" onAction={() => nav.navigate('Tabs', {screen: 'Activity'})}>
            {recent === null ? <SkeletonList rows={3} /> : recent.length === 0 ? (
              <EmptyState icon="receipt" title="No payments yet"
                          message="Add money, or ask someone to touch their phone to yours." action="Add money"
                          onAction={() => nav.navigate('AddMoney')} />
            ) : recent.map((it, i) => (
              <View key={`${it.id}`}>
                {i ? <Divider inset={56} /> : null}
                <ListItem title={txTitle(it)} subtitle={txSubtitle(it, relativeTime(it.created_at))}
                          left={it.counterparty ? <Avatar name={it.counterparty.display_name} size={44} />
                            : <Avatar name={it.kind} icon={kindMeta(it.kind).icon} size={44} />}
                          value={hidden ? '••••' : `${it.amount > 0 ? '+' : ''}${formatMinor(it.amount, it.currency)}`}
                          valueTone={it.amount > 0 ? 'success' : undefined}
                          onPress={() => nav.navigate('TransactionDetail', {entryId: it.entry_id})} />
              </View>
            ))}
          </Section>
          {hardware.mode === 'simulator' ? (
            <Text variant="caption" tone="faint" center onPress={() => nav.navigate('Simulator')}
                  style={{marginTop: 22, padding: 8}}>This is a demo phone. Change what it pretends.</Text>
          ) : null}
        </View>
      </ScrollView>

      <Sheet visible={leaving} onClose={() => setLeaving(false)} title="Take money out">
        <ListItem title="To a bank account" subtitle="Also telebirr and M-PESA" chevron testID="out-bank"
                  left={<Avatar name="bank" icon="bank" />} onPress={() => {
                    setLeaving(false);
                    nav.navigate('ToBank');
                  }} />
        <Divider inset={56} />
        <ListItem title="As cash, from an agent" subtitle="You get a code to show them" chevron testID="out-cash"
                  left={<Avatar name="cash" icon="cashout" />} onPress={() => {
                    setLeaving(false);
                    nav.navigate('CashOut');
                  }} />
      </Sheet>
      <Sheet visible={more} onClose={() => setMore(false)} title="Everything else">
        <View style={{flexDirection: 'row', flexWrap: 'wrap', rowGap: 18, marginTop: 4}}>
          {everything.map(x => (
            <View key={x.label} style={{width: '25%'}}>
              <QuickAction icon={x.icon} label={x.label} onPress={go(x.go)} />
            </View>
          ))}
        </View>
      </Sheet>
    </View>
  );
}
