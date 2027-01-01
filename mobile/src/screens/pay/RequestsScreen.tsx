import {useFocusEffect} from '@react-navigation/native';
import React, {useCallback, useState} from 'react';
import {RefreshControl, View} from 'react-native';
import type {PaymentRequestItem} from '../../api/client';
import {uuidv4} from '../../lib/bytes';
import {relativeTime} from '../../lib/format';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Avatar, Button, Card, EmptyState, Pill, Row, Screen, Segmented, SkeletonList, Text} from '../../ui/components';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

const STATUS = {PENDING: {label: 'Waiting', tone: 'warning'}, PAID: {label: 'Paid', tone: 'success'},
  DECLINED: {label: 'Said no', tone: 'danger'}, CANCELLED: {label: 'Cancelled', tone: 'neutral'},
  EXPIRED: {label: 'Ran out', tone: 'neutral'}} as const;

export function RequestsScreen({navigation}: MainScreenProps<'Requests'>): React.JSX.Element {
  const t = useTheme();
  const toast = useToast();
  const {api, hardware, refresh, refreshRequests} = useApp();
  const confirm = useConfirm();
  const [tab, setTab] = useState<'incoming' | 'outgoing'>('incoming');
  const [items, setItems] = useState<PaymentRequestItem[] | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try {
      setItems((await api.requests(tab)).items);
    } catch (e) {
      setItems(prev => prev ?? []);
      toast({tone: 'danger', title: 'Couldn\'t load requests', message: errorText(e)});
    }
  }, [api, tab, toast]);

  useFocusEffect(useCallback(() => {
    setItems(null);
    void load();
  }, [load]));

  async function act(r: PaymentRequestItem, action: 'pay' | 'decline' | 'cancel'): Promise<void> {
    setBusyId(r.id);
    try {
      if (action === 'pay') {
        const key = uuidv4();
        await api.withStepUp(confirm({title: `Pay ${r.counterparty.display_name}`, amount: r.amount, currency: r.currency,
          avatar: r.counterparty.display_name}), tok => api.payRequest(r.id, key, tok));
        toast({tone: 'success', title: `Paid ${r.counterparty.display_name}`, message: formatMinor(r.amount, r.currency)});
        void refresh();
      } else if (action === 'decline') {
        await api.declineRequest(r.id);
      } else {
        await api.cancelRequest(r.id);
      }
      await Promise.all([load(), refreshRequests()]);
    } catch (e) {
      toast({tone: 'danger', title: 'Something went wrong', message: errorText(e)});
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Screen title="Requests" onBack={() => navigation.goBack()}
            right={<Button title="New" icon="plus" size="md" kind="secondary" onPress={() => navigation.navigate('Request')} />}
            refreshControl={<RefreshControl refreshing={refreshing} tintColor={t.c.textMuted} onRefresh={async () => {
              setRefreshing(true);
              await load();
              setRefreshing(false);
            }} />}>
      <Segmented<'incoming' | 'outgoing'> value={tab} onChange={setTab} options={[{value: 'incoming', label: 'To pay'},
        {value: 'outgoing', label: 'Sent'}]} />
      <View style={{gap: 12, marginTop: 16}}>
        {items === null ? <SkeletonList rows={3} /> : items.length === 0 ? (
          <EmptyState icon="request" title={tab === 'incoming' ? 'You\'re all caught up' : 'No requests sent'}
                      message={tab === 'incoming' ? 'Requests from friends will appear here.'
                        : 'Ask a friend to pay you back in seconds.'}
                      action={tab === 'outgoing' ? 'Request money' : undefined}
                      onAction={() => navigation.navigate('Request')} />
        ) : items.map(r => (
          <Card key={r.id}>
            <Row gap={12}>
              <Avatar name={r.counterparty.display_name} />
              <View style={{flex: 1}}>
                <Text variant="subhead" numberOfLines={1}>{r.counterparty.display_name}</Text>
                <Text variant="caption" tone="muted" numberOfLines={1}>
                  {r.memo || 'No note'}, {relativeTime(r.created_at)}
                </Text>
              </View>
              <View style={{alignItems: 'flex-end', gap: 4}}>
                <Text variant="subhead">{formatMinor(r.amount, r.currency)}</Text>
                <Pill label={STATUS[r.status].label} tone={STATUS[r.status].tone} />
              </View>
            </Row>
            {r.status === 'PENDING' ? (
              <Row gap={10} style={{marginTop: 14}}>
                {r.direction === 'incoming' ? (
                  <>
                    <Button title="Decline" kind="ghost" size="md" style={{flex: 1}} disabled={busyId === r.id}
                            onPress={() => act(r, 'decline')} />
                    <Button title="Pay" size="md" style={{flex: 1}} loading={busyId === r.id} onPress={() => act(r, 'pay')} />
                  </>
                ) : (
                  <Button title="Cancel request" kind="danger" size="md" style={{flex: 1}} loading={busyId === r.id}
                          onPress={() => act(r, 'cancel')} />
                )}
              </Row>
            ) : null}
          </Card>
        ))}
      </View>
    </Screen>
  );
}
