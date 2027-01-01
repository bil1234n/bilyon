import {useNavigation} from '@react-navigation/native';
import type {NativeStackNavigationProp} from '@react-navigation/native-stack';
import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {ActivityIndicator, RefreshControl, SectionList, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import type {HistoryItem} from '../api/client';
import {groupByDay, kindMeta, timeLabel, txSubtitle, txTitle} from '../lib/format';
import {formatMinor} from '../lib/money';
import type {MainStackParams} from '../navigation/types';
import {useApp} from '../state/AppContext';
import {Avatar, Banner, Chip, EmptyState, ListItem, Row, Segmented, SkeletonList, Text} from '../ui/components';
import {useTheme} from '../ui/theme';
import {errorText} from './errors';

type Dir = 'all' | 'in' | 'out';

/** Full history: day-grouped, filterable, keyset-paginated (infinite scroll), live-updating. */
export function ActivityScreen(): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  const nav = useNavigation<NativeStackNavigationProp<MainStackParams>>();
  const {api, me, onEvent} = useApp();
  const [dir, setDir] = useState<Dir>('all');
  const [ccy, setCcy] = useState<string | null>(null);
  const [items, setItems] = useState<HistoryItem[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reqId = useRef(0);

  const currencies = useMemo(() => Array.from(new Set((me?.accounts ?? []).filter(a => a.kind === 'USER_WALLET')
    .map(a => a.currency))), [me]);

  const load = useCallback(async (reset: boolean, from: string | null = null) => {
    const id = ++reqId.current;
    try {
      const page = await api.history({limit: 25, cursor: reset ? null : from, wallet_only: true,
        direction: dir === 'all' ? undefined : dir, currency: ccy ?? undefined});
      if (id !== reqId.current) {
        return; // a newer filter change superseded this request
      }
      setItems(prev => (reset || !prev ? page.items : [...prev, ...page.items]));
      setCursor(page.next_cursor);
      setError(null);
    } catch (e) {
      if (id === reqId.current) {
        setError(errorText(e));
        setItems(prev => prev ?? []);
      }
    }
  }, [api, dir, ccy]);

  useEffect(() => {
    setItems(null);
    void load(true);
  }, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'transaction.posted' || e.event === 'resync') {
      void load(true);
    }
  }), [onEvent, load]);

  const sections = useMemo(() => groupByDay(items ?? []), [items]);
  const header = (
    <View style={{paddingHorizontal: 20, paddingTop: insets.top + 8, gap: 14, paddingBottom: 8}}>
      <Text variant="title">Activity</Text>
      <Segmented<Dir> value={dir} onChange={setDir} options={[{value: 'all', label: 'All'},
        {value: 'in', label: 'Money in'}, {value: 'out', label: 'Money out'}]} />
      {currencies.length > 1 ? (
        <Row wrap>
          <Chip label="All currencies" active={ccy === null} onPress={() => setCcy(null)} />
          {currencies.map(c => <Chip key={c} label={c} active={ccy === c} onPress={() => setCcy(c)} />)}
        </Row>
      ) : null}
      {error ? <Banner tone="danger" title="Couldn't load activity" message={error} /> : null}
    </View>
  );

  return (
    <View style={{flex: 1, backgroundColor: t.c.bg}}>
      <SectionList
        sections={sections}
        keyExtractor={it => String(it.id)}
        ListHeaderComponent={header}
        stickySectionHeadersEnabled={false}
        contentContainerStyle={{paddingBottom: 40}}
        refreshControl={<RefreshControl refreshing={refreshing} tintColor={t.c.textMuted} onRefresh={async () => {
          setRefreshing(true);
          await load(true);
          setRefreshing(false);
        }} />}
        renderSectionHeader={({section}) => (
          <Text variant="overline" tone="faint" style={{paddingHorizontal: 20, paddingTop: 18, paddingBottom: 4}}>
            {section.title}
          </Text>
        )}
        renderItem={({item}) => (
          <View style={{paddingHorizontal: 20}}>
            <ListItem testID="activity-row" title={txTitle(item)} subtitle={txSubtitle(item, timeLabel(item.created_at))}
                      left={item.counterparty ? <Avatar name={item.counterparty.display_name} />
                        : <Avatar name={item.kind} icon={kindMeta(item.kind).icon} />}
                      value={`${item.amount > 0 ? '+' : ''}${formatMinor(item.amount, item.currency)}`}
                      valueTone={item.amount > 0 ? 'success' : undefined}
                      onPress={() => nav.navigate('TransactionDetail', {entryId: item.entry_id})} />
          </View>
        )}
        ListEmptyComponent={items === null ? <View style={{paddingHorizontal: 20}}><SkeletonList rows={6} /></View> : (
          <EmptyState icon="activity" title="Nothing here yet"
                      message={dir === 'all' ? 'Your payments will show up here.' : 'No transactions match this filter.'} />
        )}
        onEndReachedThreshold={0.4}
        onEndReached={async () => {
          if (!cursor || loadingMore) {
            return;
          }
          setLoadingMore(true);
          await load(false, cursor);
          setLoadingMore(false);
        }}
        ListFooterComponent={loadingMore ? <ActivityIndicator style={{marginTop: 12}} color={t.c.textMuted} /> : null}
      />
    </View>
  );
}
