/** Notification inbox, identity verification (KYC levels) and monthly statements. */
import React, {useCallback, useEffect, useMemo, useState} from 'react';
import {Image, Linking, SectionList, View} from 'react-native';
import {launchCamera, launchImageLibrary} from 'react-native-image-picker';
import {KycStatus, NotificationItem} from '../../api/client';
import {groupByDay, relativeTime, timeLabel} from '../../lib/format';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {
  Avatar, Banner, Button, Card, Chip, Divider, EmptyState, ListItem, Pill, ProgressBar, Row, Screen, Section,
  SkeletonList, Text, TextField,
} from '../../ui/components';
import {IconName} from '../../ui/Icon';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

const KIND_ICON: Record<string, IconName> = {
  'transaction.posted': 'wallet', 'request.received': 'request', 'payment.prompt': 'store', 'refund.received': 'undo',
  'invoice.received': 'receipt', 'subscription.payment_failed': 'alert', 'bill.paid': 'bolt', 'kyc.updated': 'idcard',
  'merchant.payment_received': 'store', 'invoice.paid': 'receipt', 'security.event': 'shield',
  'bill.pending': 'clock', 'bill.refunded': 'undo', 'dispute.created': 'shield', 'dispute.updated': 'shield',
  'dispute.resolved': 'shield', 'team.invited': 'user', 'request.reminder': 'request', 'business.checked': 'store',
  'cashout.completed': 'cashout', 'cashin.completed': 'plus', 'payout.returned': 'refresh', 'payment.charged': 'store',
  'payment.released': 'refresh', 'payout.received': 'store', 'bulk_payout.ready': 'send', 'bulk_payout.done': 'check',
  'wallet.topped_up': 'plus', 'bank_transfer.paid': 'bank', 'bank_transfer.returned': 'refresh',
  'partner.invited': 'store', 'partner.answered': 'store', 'refund.failed': 'alert',
};

export function NotificationsScreen({navigation}: MainScreenProps<'Notifications'>): React.JSX.Element {
  const t = useTheme();
  const {api, onEvent} = useApp();
  const [items, setItems] = useState<NotificationItem[] | null>(null);
  const [unread, setUnread] = useState(0);

  const load = useCallback(async () => {
    const r = await api.notifications();
    setItems(r.items);
    setUnread(r.unread);
  }, [api]);
  useEffect(() => {
    void load().catch(() => setItems([]));
  }, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'notification.created') {
      void load();
    }
  }), [onEvent, load]);

  const open = (n: NotificationItem) => {
    void api.markNotificationsRead([n.id]);
    setItems(xs => xs?.map(x => (x.id === n.id ? {...x, read: true} : x)) ?? null);
    const d = n.data as Record<string, string>;
    if (n.kind === 'payment.prompt' && d.payment_id) {
      navigation.navigate('Checkout', {id: d.payment_id});
    } else if (n.kind === 'invoice.received' && d.invoice_id) {
      navigation.navigate('Invoice', {id: d.invoice_id});
    } else if (n.kind === 'request.received' || n.kind === 'request.reminder') {
      navigation.navigate('Requests');
    } else if (n.kind === 'kyc.updated') {
      navigation.navigate('Verification');
    } else if (n.kind === 'business.checked' || n.kind === 'merchant.payment_received') {
      navigation.navigate('Business', d.merchant_id ? {id: d.merchant_id} : undefined);
    } else if ((n.kind === 'bulk_payout.ready' || n.kind === 'bulk_payout.done') && d.batch_id) {
      navigation.navigate('BulkPayout', {id: d.batch_id});
    } else if (n.kind === 'security.event') {
      navigation.navigate('Security');
    } else if (['transaction.posted', 'wallet.topped_up', 'bank_transfer.paid', 'bank_transfer.returned'].includes(n.kind)
      && d.entry_id) {
      navigation.navigate('TransactionDetail', {entryId: d.entry_id});
    }
  };

  const sections = useMemo(() => groupByDay(items ?? []), [items]);
  return (
    <Screen title="Notifications" onBack={() => navigation.goBack()} scroll={false}
            right={unread ? <Button title="Mark all read" kind="ghost" size="md" onPress={async () => {
              await api.markNotificationsRead();
              await load();
            }} /> : undefined}>
      {items === null ? <SkeletonList rows={6} /> : items.length === 0 ? (
        <EmptyState icon="bell" title="You're all caught up" message="Payments, requests, bills and security alerts appear here." />
      ) : (
        <SectionList sections={sections} keyExtractor={n => n.id} stickySectionHeadersEnabled={false}
                     showsVerticalScrollIndicator={false} contentContainerStyle={{paddingBottom: 32}}
                     renderSectionHeader={({section}) => (
                       <Text variant="overline" tone="muted" style={{marginTop: 18, marginBottom: 8}}>{section.title}</Text>
                     )}
                     renderItem={({item: n, index, section}) => {
                       const first = index === 0;
                       const last = index === section.data.length - 1;
                       return (
                         <View style={{paddingHorizontal: 16, backgroundColor: t.c.surface, borderColor: t.c.border,
                           borderLeftWidth: 1, borderRightWidth: 1, borderTopWidth: first ? 1 : 0, borderBottomWidth: last ? 1 : 0,
                           borderTopLeftRadius: first ? t.radius.lg : 0, borderTopRightRadius: first ? t.radius.lg : 0,
                           borderBottomLeftRadius: last ? t.radius.lg : 0, borderBottomRightRadius: last ? t.radius.lg : 0}}>
                           {first ? null : <Divider inset={56} />}
                           <ListItem title={n.title} subtitle={n.body || relativeTime(n.created_at)}
                                     testID="notification-row" onPress={() => open(n)}
                                     left={<Avatar name={n.kind} icon={KIND_ICON[n.kind] ?? 'bell'} />}
                                     right={(
                                       <View style={{alignItems: 'flex-end', gap: 8, alignSelf: 'flex-start', paddingTop: 3}}>
                                         <Text variant="caption" tone="faint">{timeLabel(n.created_at)}</Text>
                                         {n.read ? null : <View style={{width: 9, height: 9, borderRadius: 5,
                                           backgroundColor: t.c.accent}} accessibilityLabel="unread" />}
                                       </View>
                                     )} />
                         </View>
                       );
                     }} />
      )}
    </Screen>
  );
}

export interface IdDocument {
  base64: string;
  uri?: string;
  bytes: number;
}

const MAX_DOC_BYTES = 2 * 1024 * 1024;

/** Take or pick a photo of a document; the server accepts PNG/JPEG under 2 MB, so the image is resized first. */
export function DocumentPhoto({doc, onChange, onError, title = 'Photo of your ID'}: {doc: IdDocument | null;
  onChange(d: IdDocument | null): void; onError(msg: string | null): void; title?: string}): React.JSX.Element {
  const pick = async (source: 'camera' | 'library') => {
    onError(null);
    const opts = {mediaType: 'photo' as const, includeBase64: true, maxWidth: 1600, maxHeight: 1600, quality: 0.7 as const};
    const res = source === 'camera' ? await launchCamera({...opts, saveToPhotos: false}) : await launchImageLibrary(opts);
    if (res.didCancel) {
      return;
    }
    const a = res.assets?.[0];
    if (res.errorCode || !a?.base64) {
      onError(res.errorCode === 'camera_unavailable' ? 'No camera available. Choose a photo instead.'
        : res.errorCode === 'permission' ? 'Allow camera access in Settings to take a photo.' : "Couldn't read that photo.");
      return;
    }
    const bytes = Math.floor(a.base64.length * 3 / 4);
    if (bytes > MAX_DOC_BYTES || !/image\/(jpe?g|png)/.test(a.type ?? 'image/jpeg')) {
      onError('Use a JPEG or PNG photo under 2 MB.');
      return;
    }
    onChange({base64: a.base64, uri: a.uri, bytes});
  };
  return (
    <Card style={{marginBottom: 14}}>
      <Row style={{justifyContent: 'space-between'}}>
        <View style={{flex: 1}}>
          <Text variant="subhead">{title}</Text>
          <Text variant="caption" tone="muted">
            {doc ? `Added, ${Math.round(doc.bytes / 1024)} KB` : 'Front side, all four corners visible, no glare'}
          </Text>
        </View>
        {doc ? <Pill label="Ready" tone="success" icon="check" /> : null}
      </Row>
      {doc?.uri ? <Image source={{uri: doc.uri}} style={{height: 150, borderRadius: 12, marginTop: 12}}
                         resizeMode="cover" accessibilityLabel="ID photo preview" /> : null}
      <Row gap={8} style={{marginTop: 12}}>
        <Button title={doc ? 'Retake' : 'Take photo'} kind="secondary" icon="scan" style={{flex: 1}}
                onPress={() => void pick('camera')} />
        <Button title="Choose photo" kind="ghost" style={{flex: 1}} onPress={() => void pick('library')} />
      </Row>
    </Card>
  );
}

const ID_TYPES = [{v: 'fayda', l: 'Fayda ID'}, {v: 'kebele', l: 'Kebele ID'}, {v: 'passport', l: 'Passport'},
  {v: 'driving', l: 'Driving licence'}];

export function VerificationScreen({navigation}: MainScreenProps<'Verification'>): React.JSX.Element {
  const toast = useToast();
  const {api, refresh, onEvent} = useApp();
  const [st, setSt] = useState<KycStatus | null>(null);
  const [form, setForm] = useState({full_name: '', date_of_birth: '', id_type: 'fayda', id_number: '', address: ''});
  const [doc, setDoc] = useState<IdDocument | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => setSt(await api.kyc()), [api]);
  useEffect(() => {
    void load().catch(e => setError(errorText(e)));
  }, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'kyc.updated') {
      void load();
      void refresh();
    }
  }), [onEvent, load, refresh]);

  if (!st) {
    return <Screen title="Verification" onBack={() => navigation.goBack()}><SkeletonList rows={4} /></Screen>;
  }
  const next = st.levels.find(l => l.level === st.level + 1);
  return (
    <Screen title="Verification" subtitle="Higher levels unlock higher limits" onBack={() => navigation.goBack()}>
      <Card>
        <Row style={{justifyContent: 'space-between', marginBottom: 2}}>
          <Text variant="caption" tone="muted">Your level</Text>
          <Pill label={st.level === 2 ? 'Fully verified' : st.pending ? 'In review' : 'You can go higher'}
                tone={st.level === 2 ? 'success' : st.pending ? 'warning' : 'primary'} icon="idcard" />
        </Row>
        <Text variant="title" testID="kyc-level" style={{marginBottom: 8}}>Level {st.level}, {st.level_name}</Text>
        <ProgressBar value={(st.level + 1) / 3} />
        <Text variant="caption" tone="muted" style={{marginTop: 8}}>
          Up to {formatMinor(st.limits.single, 'ETB')} per payment, {formatMinor(st.limits.daily, 'ETB')} per day
        </Text>
      </Card>
      {st.frozen ? <View style={{marginTop: 12}}><Banner tone="danger" title="Your account is on hold"
                                                         message="Contact Bilyon support to restore payments." /></View> : null}
      {st.last_decision?.status === 'rejected' ? (
        <View style={{marginTop: 12}}><Banner tone="warning" title="Your last verification wasn't approved"
                                              message={st.last_decision.reason ?? undefined} /></View>
      ) : null}
      <Section title="Levels">
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {st.levels.map((l, i) => (
            <View key={l.level}>
              {i ? <Divider /> : null}
              <ListItem title={`Level ${l.level}, ${l.name}`} subtitle={`${l.requires.join(', ')}, ${formatMinor(l.single,
                'ETB')} per payment`} right={l.level <= st.level ? <Pill label="Done" tone="success" icon="check" /> : undefined} />
            </View>
          ))}
        </Card>
      </Section>
      {st.pending ? (
        <View style={{marginTop: 16}}><Banner tone="info" icon="clock" title={`Level ${st.pending.level} is being reviewed`}
                                              message="Usually within a few hours. We'll notify you." /></View>
      ) : next ? (
        <Section title={next.level === 1 ? 'Verify your ID' : 'Level 2: ID photo and address'}>
          <TextField label="Full name (as on your ID)" value={form.full_name} accessibilityLabel="Full name on ID"
                     onChangeText={v => setForm(f => ({...f, full_name: v}))} autoCapitalize="words" />
          <TextField label="Date of birth (YYYY-MM-DD)" value={form.date_of_birth} placeholder="1995-04-21"
                     accessibilityLabel="Date of birth" keyboardType="numbers-and-punctuation"
                     onChangeText={v => setForm(f => ({...f, date_of_birth: v}))} />
          <Row gap={8} wrap style={{marginBottom: 14}}>
            {ID_TYPES.map(x => <Chip key={x.v} label={x.l} active={form.id_type === x.v}
                                     onPress={() => setForm(f => ({...f, id_type: x.v}))} />)}
          </Row>
          <TextField label={form.id_type === 'fayda' ? 'Fayda FIN (12 digits)' : 'ID number'} value={form.id_number}
                     accessibilityLabel="ID number" onChangeText={v => setForm(f => ({...f, id_number: v}))}
                     autoCapitalize="characters" />
          {next.level === 2 ? (
            <>
              <TextField label="Home address (sub-city, woreda, house no.)" value={form.address}
                         accessibilityLabel="Home address" onChangeText={v => setForm(f => ({...f, address: v}))} />
              <DocumentPhoto doc={doc} onChange={setDoc} onError={setError} />
            </>
          ) : null}
          {error ? <Banner tone="danger" title={error} /> : null}
          <Button title="Submit for review" loading={busy} style={{marginTop: 8}}
                  disabled={!form.full_name || !/^\d{4}-\d{2}-\d{2}$/.test(form.date_of_birth) || form.id_number.length < 5
                    || (next.level === 2 && (form.address.trim().length < 5 || !doc))}
                  onPress={async () => {
                    setBusy(true);
                    setError(null);
                    try {
                      const {address, ...base} = form;
                      setSt(await api.submitKyc(next.level === 2 && doc
                        ? {level: 2, ...base, address: address.trim(), document_base64: doc.base64}
                        : {level: 1, ...base}));
                      setDoc(null);
                      toast({tone: 'success', title: 'Submitted for review'});
                    } catch (e) {
                      setError(errorText(e));
                    } finally {
                      setBusy(false);
                    }
                  }} />
        </Section>
      ) : null}
    </Screen>
  );
}

function lastMonths(n: number): {value: string; label: string}[] {
  const d = new Date();
  return Array.from({length: n}, (_, i) => {
    const x = new Date(d.getFullYear(), d.getMonth() - i, 1);
    return {value: `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}`,
      label: x.toLocaleDateString(undefined, {month: 'short', year: 'numeric'})};
  });
}

export function StatementsScreen({navigation}: MainScreenProps<'Statements'>): React.JSX.Element {
  const toast = useToast();
  const {api, me} = useApp();
  const months = useMemo(() => lastMonths(6), []);
  const currencies = (me?.accounts ?? []).filter(a => a.kind === 'USER_WALLET').map(a => a.currency);
  const [month, setMonth] = useState(months[0]?.value ?? '');
  const [cur, setCur] = useState(currencies.includes('ETB') ? 'ETB' : currencies[0] ?? 'ETB');
  const [busy, setBusy] = useState<'pdf' | 'csv' | null>(null);

  const open = async (format: 'pdf' | 'csv') => {
    setBusy(format);
    try {
      const {url} = await api.statementLink(month, cur, format);
      await Linking.openURL(url);
    } catch (e) {
      toast({tone: 'danger', title: errorText(e)});
    } finally {
      setBusy(null);
    }
  };
  return (
    <Screen title="Statements" subtitle="Every transaction, month by month" onBack={() => navigation.goBack()}>
      <Section title="Month" style={{marginTop: 4}}>
        <Row gap={8} wrap>{months.map(m => <Chip key={m.value} label={m.label} active={month === m.value}
                                                onPress={() => setMonth(m.value)} />)}</Row>
      </Section>
      {currencies.length > 1 ? (
        <Section title="Wallet">
          <Row gap={8} wrap>{currencies.map(c => <Chip key={c} label={c} active={cur === c} onPress={() => setCur(c)} />)}</Row>
        </Section>
      ) : null}
      <View style={{gap: 10, marginTop: 24}}>
        <Button title="Open PDF statement" icon="receipt" onPress={() => open('pdf')} loading={busy === 'pdf'} />
        <Button title="Download CSV" kind="secondary" onPress={() => open('csv')} loading={busy === 'csv'} />
      </View>
      <Text variant="caption" tone="faint" center style={{marginTop: 16}}>
        Opening balance, every transaction with a running balance, and the closing balance. Links expire in 5 minutes.
      </Text>
    </Screen>
  );
}
