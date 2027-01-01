/** A bill after it was sent: how much is in, who still owes, one tap to remind them. Updates by itself. */
import React, {useCallback, useEffect, useState} from 'react';
import {View} from 'react-native';
import type {SplitBill} from '../../api/client';
import {firstName, relativeTime, timeLabel} from '../../lib/format';
import {formatMinor, formatShort} from '../../lib/money';
import {useApp} from '../../state/AppContext';
import {Avatar, Button, Card, Divider, HeroCard, ListItem, Pill, Sheet, Text} from '../../ui/components';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

const STATUS = {waiting: {label: 'Waiting', tone: 'warning'}, paid: {label: 'Paid', tone: 'success'},
  declined: {label: 'Said no', tone: 'danger'}, removed: {label: 'Settled in cash', tone: 'neutral'},
  expired: {label: 'Ran out', tone: 'neutral'}} as const;
type Person = SplitBill['people'][number];

export function useBill(id: string | null, first: SplitBill | null): [SplitBill | null, () => Promise<void>] {
  const {api, onEvent} = useApp();
  const [bill, setBill] = useState(first);
  const load = useCallback(async () => {
    if (id) {
      setBill(await api.getSplitBill(id));
    }
  }, [api, id]);
  useEffect(() => {
    if (id && bill?.id !== id) {
      void load().catch(() => undefined);
    }
  }, [id, bill?.id, load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'resync' || (e.event === 'request.updated' && e.data.bill_id === id)) {
      void load().catch(() => undefined);
    }
  }), [onEvent, load, id]);
  return [bill, load];
}

export function BillView({bill, reload}: {bill: SplitBill; reload(): Promise<void>}): React.JSX.Element {
  const t = useTheme();
  const toast = useToast();
  const {api, session} = useApp();
  const [open, setOpen] = useState<Person | null>(null);
  const [busy, setBusy] = useState(false);
  const waiting = bill.people.filter(p => p.status === 'waiting');
  const next = bill.can_remind_at && Date.parse(bill.can_remind_at) > Date.now() ? bill.can_remind_at : null;
  const done = bill.asked ? bill.collected / bill.asked : 1;

  async function run(job: () => Promise<unknown>, ok: string): Promise<void> {
    setBusy(true);
    try {
      await job();
      await reload();
      setOpen(null);
      toast({tone: 'success', title: ok});
    } catch (e) {
      toast({tone: 'danger', title: errorText(e)});
    } finally {
      setBusy(false);
    }
  }

  return (
    <View style={{gap: 18}}>
      <HeroCard seed={bill.id}>
        <Text variant="callout" color={t.c.onHeroMuted}>{bill.memo || 'Shared bill'}, {relativeTime(bill.created_at)}</Text>
        <Text variant="money" color={t.c.onHero} testID="bill-collected" style={{marginTop: 4}}>
          {formatMinor(bill.collected, bill.currency)}
        </Text>
        <Text variant="callout" color={t.c.onHeroMuted}>
          {bill.settled ? 'Everyone has paid you back' : `is in, out of ${formatShort(bill.asked, bill.currency)}`}
        </Text>
        <View style={{height: 8, borderRadius: 4, marginTop: 14, backgroundColor: t.c.heroRaised, overflow: 'hidden'}}
              accessibilityRole="progressbar" accessibilityValue={{min: 0, max: 100, now: Math.round(done * 100)}}>
          <View style={{height: 8, borderRadius: 4, width: `${Math.round(done * 100)}%`, backgroundColor: t.c.primary}} />
        </View>
      </HeroCard>
      <Card padded={false} style={{paddingHorizontal: 16}}>
        {bill.people.map((p, i) => (
          <View key={p.request_id}>
            {i ? <Divider inset={56} /> : null}
            <ListItem title={p.name} subtitle={formatMinor(p.amount, bill.currency)} left={<Avatar name={p.name} />}
                      right={<Pill label={STATUS[p.status].label} tone={STATUS[p.status].tone}
                                   icon={p.status === 'paid' ? 'check' : undefined} />}
                      onPress={p.status === 'waiting' ? () => setOpen(p) : undefined} chevron={p.status === 'waiting'} />
          </View>
        ))}
        <Divider inset={56} />
        <ListItem title="You" subtitle={bill.own_share > 0 ? `Your own part, ${formatMinor(bill.own_share, bill.currency)}`
          : 'Not part of this one'} left={<Avatar name={session?.user.display_name ?? 'You'} />} />
      </Card>
      {waiting.length ? (
        <View style={{gap: 8}}>
          <Button title={waiting.length === 1 ? `Remind ${firstName((waiting[0] as Person).name)}` : `Remind ${waiting.length} people`}
                  icon="bell" kind="secondary" disabled={!!next} loading={busy && !open}
                  onPress={() => void run(() => api.remindSplitBill(bill.id), 'Reminder sent')} />
          {next ? <Text variant="caption" tone="muted" center>You can remind them again at {timeLabel(next)}</Text> : null}
        </View>
      ) : null}
      <Sheet visible={!!open} onClose={() => setOpen(null)} title={open?.name}>
        <Text variant="callout" tone="muted" style={{marginBottom: 18}}>
          Did {open ? firstName(open.name) : ''} give you {open ? formatShort(open.amount, bill.currency) : ''} some other way?
          Take them off the bill and they won't be asked again.
        </Text>
        <Button title="They paid me in cash" loading={busy} onPress={() => {
          if (open) {
            void run(() => api.cancelRequest(open.request_id), `${firstName(open.name)} is off the bill`);
          }
        }} />
      </Sheet>
    </View>
  );
}
