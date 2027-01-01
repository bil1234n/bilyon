import React, {useCallback, useEffect, useState} from 'react';
import {View} from 'react-native';
import {Biller, BillPaymentItem, SavedBillerItem} from '../../api/client';
import {relativeTime} from '../../lib/format';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Avatar, Card, Divider, EmptyState, ListItem, Row, Screen, Section, SkeletonList, Text} from '../../ui/components';
import {Icon, IconName} from '../../ui/Icon';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

export const CATEGORY: Record<string, {label: string; icon: IconName}> = {
  airtime: {label: 'Airtime', icon: 'phone'},
  electricity: {label: 'Electricity', icon: 'bolt'},
  water: {label: 'Water', icon: 'drop'},
  tv: {label: 'TV', icon: 'tv'},
  internet: {label: 'Internet', icon: 'wifi'},
};

/** telebirr-style "Pay bills": categories, saved accounts and recent payments. */
export function BillsScreen({navigation, route}: MainScreenProps<'Bills'>): React.JSX.Element {
  const t = useTheme();
  const toast = useToast();
  const {api} = useApp();
  const [billers, setBillers] = useState<Biller[] | null>(null);
  const [saved, setSaved] = useState<SavedBillerItem[]>([]);
  const [recent, setRecent] = useState<BillPaymentItem[]>([]);
  const [cat, setCat] = useState<string | null>(route.params?.category ?? null);

  const load = useCallback(async () => {
    try {
      const [b, s, r] = await Promise.all([api.billers(), api.savedBillers(), api.bills()]);
      setBillers(b.items);
      setSaved(s.items);
      setRecent(r.items.slice(0, 8));
    } catch (e) {
      toast({tone: 'danger', title: errorText(e)});
    }
  }, [api, toast]);
  useEffect(() => {
    void load();
  }, [load]);

  const shown = (billers ?? []).filter(b => !cat || b.category === cat);
  if (billers?.length === 0) {
    return (
      <Screen title="Pay bills" onBack={() => navigation.goBack()}>
        <EmptyState icon="bolt" title="Bills are coming soon"
                    message="Electricity, water, airtime and TV will show up here as soon as we're connected to them." />
      </Screen>
    );
  }
  return (
    <Screen title="Pay bills" subtitle="Electricity, water, airtime, TV and internet" onBack={() => navigation.goBack()}>
      <Row gap={10} style={{justifyContent: 'space-between'}}>
        {Object.entries(CATEGORY).map(([k, v]) => {
          const on = cat === k;
          return (
            <View key={k} style={{alignItems: 'center', flex: 1}}>
              <Card onPress={() => setCat(on ? null : k)} style={{width: 56, height: 56, padding: 0, alignItems: 'center',
                justifyContent: 'center', backgroundColor: on ? t.c.primary : t.c.surfaceAlt}}>
                <Icon name={v.icon} color={on ? t.c.onPrimary : t.c.accent} />
              </Card>
              <Text variant="caption" style={{marginTop: 6}} tone={on ? 'primary' : undefined}>{v.label}</Text>
            </View>
          );
        })}
      </Row>

      {saved.length && !cat ? (
        <Section title="Saved">
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {saved.map((s, i) => (
              <View key={s.id}>
                {i ? <Divider inset={56} /> : null}
                <ListItem title={s.nickname || s.biller_name} subtitle={`${s.biller_name}, ${s.account_number}`} chevron
                          left={<Avatar name={s.biller} icon={CATEGORY[s.category]?.icon ?? 'receipt'} />}
                          onPress={() => navigation.navigate('BillPay', {biller: s.biller, account: s.account_number})} />
              </View>
            ))}
          </Card>
        </Section>
      ) : null}

      <Section title={cat ? CATEGORY[cat]?.label ?? 'Billers' : 'All billers'}>
        {billers === null ? <SkeletonList rows={4} /> : (
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {shown.map((b, i) => (
              <View key={b.code}>
                {i ? <Divider inset={56} /> : null}
                <ListItem title={b.name} subtitle={b.kind === 'postpaid' ? 'Pay your bill' : 'Choose an amount'} chevron
                          testID={`biller-${b.code}`} left={<Avatar name={b.code} icon={CATEGORY[b.category]?.icon ?? 'receipt'} />}
                          onPress={() => navigation.navigate('BillPay', {biller: b.code})} />
              </View>
            ))}
          </Card>
        )}
      </Section>

      <Section title="Recent">
        {recent.length === 0 ? <EmptyState icon="receipt" title="No bills paid yet" /> : (
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {recent.map((r, i) => (
              <View key={r.id}>
                {i ? <Divider inset={56} /> : null}
                <ListItem title={r.biller_name} subtitle={`${r.account_number}, ${relativeTime(r.created_at)}`}
                          value={formatMinor(r.amount, r.currency)}
                          left={<Avatar name={r.biller} icon={CATEGORY[r.category]?.icon ?? 'receipt'} />}
                          onPress={() => navigation.navigate('BillReceipt', {bill: r})} />
              </View>
            ))}
          </Card>
        )}
      </Section>
    </Screen>
  );
}
