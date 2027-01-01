/**
 * Approving a list of people to pay. It was prepared on the web, where a stolen password could have changed it, so this
 * is the one place it can be sent from: the owner's own phone, with everything they are agreeing to in front of them.
 */
import React, {useCallback, useEffect, useState} from 'react';
import {View} from 'react-native';
import type {BulkPayout, BulkPayoutItem} from '../../api/client';
import {relativeTime} from '../../lib/format';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {
  Avatar, Banner, Button, Card, CheckRow, Divider, EmptyState, HeroCard, ListItem, Screen, Section, SkeletonList, Text,
} from '../../ui/components';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

type Full = BulkPayout & {items: BulkPayoutItem[]};

const LIST_WORD: Record<BulkPayout['status'], string> = {checking: 'Checking names', ready: 'Waiting for you', sending: 'Sending',
  done: 'Paid out', cancelled: 'Thrown away'};
const ITEM_WORD: Partial<Record<BulkPayoutItem['status'], string>> = {queued: 'On its way', sent: 'On its way', paid: 'Paid',
  failed: 'Came back', problem: "Can't be paid"};

const people = (n: number): string => (n === 1 ? '1 person' : `${n} people`);

export function BulkPayoutScreen({navigation, route}: MainScreenProps<'BulkPayout'>): React.JSX.Element {
  const {api} = useApp();
  const [lists, setLists] = useState<BulkPayout[] | null>(null);
  const [open, setOpen] = useState<string | undefined>(route.params?.id);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const items = (await api.bulkPayouts()).items;
      setLists(items);
      const waiting = items.filter(x => x.status === 'ready');
      if (waiting.length === 1 && waiting[0]) {
        setOpen(id => id ?? waiting[0]!.id); // one thing to do: go straight to it
      }
    } catch (e) {
      setError(errorText(e));
    }
  }, [api]);
  useEffect(() => {
    if (!open) {
      void load();
    }
  }, [open, load]);

  if (open) {
    return <OneList id={open} onBack={() => (route.params?.id || !lists || lists.length < 2 ? navigation.goBack() : setOpen(undefined))} />;
  }
  return (
    <Screen title="Pay people" onBack={() => navigation.goBack()}>
      {error ? <Banner tone="danger" title={error} /> : lists === null ? <SkeletonList rows={4} /> : lists.length === 0 ? (
        <EmptyState icon="send" title="No lists yet"
                    message="Upload one on your computer, under Pay people. Then you approve it here." />
      ) : (
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {lists.map((b, i) => (
            <View key={b.id}>
              {i ? <Divider inset={56} /> : null}
              <ListItem title={b.title} subtitle={`${people(b.count)}, ${relativeTime(b.created_at)}`} chevron
                        left={<Avatar name={b.title} icon="send" />} onPress={() => setOpen(b.id)}
                        right={(
                          <View style={{alignItems: 'flex-end'}}>
                            <Text variant="subhead">{formatMinor(b.amount, b.currency)}</Text>
                            <Text variant="caption" tone="muted">{LIST_WORD[b.status]}</Text>
                          </View>
                        )} />
            </View>
          ))}
        </Card>
      )}
    </Screen>
  );
}

function OneList({id, onBack}: {id: string; onBack(): void}): React.JSX.Element {
  const t = useTheme();
  const toast = useToast();
  const {api, onEvent} = useApp();
  const confirm = useConfirm();
  const [b, setB] = useState<Full | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setB(await api.bulkPayout(id));
    } catch (e) {
      setError(errorText(e));
    }
  }, [api, id]);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'bulk_payout.done' || e.event === 'bulk_payout.ready') {
      void load();
    }
  }), [onEvent, load]);

  if (error || !b) {
    return (
      <Screen title="Pay people" onBack={onBack}>
        {error ? <EmptyState icon="alert" title="Can't open this list" message={error} /> : <SkeletonList rows={6} />}
      </Screen>
    );
  }

  const total = b.amount + b.fees;
  const ready = b.status === 'ready';
  const blocked = b.problems > 0;
  // what needs a look comes first
  const weight = (i: BulkPayoutItem) => (i.status === 'problem' || i.status === 'failed' ? 0 : i.match === 'different' ? 1 : i.match === 'close' ? 2 : 3);
  const items = [...b.items].sort((x, y) => weight(x) - weight(y));

  const approve = async () => {
    setBusy(true);
    try {
      const done = await api.withStepUp(
        confirm({title: b.title, subtitle: `${people(b.count)} from ${b.business}`, amount: total, currency: b.currency, avatar: b.business}),
        tok => api.approveBulkPayout(b.id, {amount: total, count: b.count, accept_different_names: checked}, tok));
      setB(done);
      toast({tone: 'success', title: 'Approved', message: `${people(b.count)} get${b.count === 1 ? 's' : ''} paid now.`});
    } catch (e) {
      if ((e as {code?: string}).code !== 'CONFIRM_CANCELLED') {
        toast({tone: 'danger', title: errorText(e)});
        void load();
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen title={b.title} subtitle={b.business} onBack={onBack} footer={ready ? (
      <View style={{gap: 10}}>
        {b.different && !blocked ? (
          <CheckRow checked={checked} onChange={setChecked} testID="names-checked"
                    label={`I checked the ${b.different === 1 ? "name that doesn't" : `${b.different} names that don't`} match`} />
        ) : null}
        <Button title={`Approve ${formatMinor(total, b.currency)}`} icon="lock" size="lg" loading={busy} onPress={approve}
                disabled={busy || blocked || (b.different > 0 && !checked)} testID="approve-list" />
        <Button title="Throw it away" kind="ghost" disabled={busy} onPress={async () => {
          try {
            await api.cancelBulkPayout(b.id);
            toast({tone: 'info', title: 'Nobody was paid'});
            onBack();
          } catch (e) {
            toast({tone: 'danger', title: errorText(e)});
          }
        }} />
      </View>
    ) : undefined}>
      <HeroCard seed={b.title}>
        <Text variant="callout" color={t.c.onHeroMuted}>{ready ? 'Leaves your shop\'s balance' : LIST_WORD[b.status]}</Text>
        <Text variant="money" color={t.c.onHero} style={{marginTop: 2}} testID="list-total">{formatMinor(total, b.currency)}</Text>
        <Text variant="callout" color={t.c.onHeroMuted} style={{marginTop: 4}}>
          {people(b.count)}{b.fees ? `, with ${formatMinor(b.fees, b.currency)} in bank fees` : ', no fees'}
        </Text>
      </HeroCard>
      {ready && blocked ? (
        <View style={{marginTop: 12}}>
          <Banner tone="danger" title={`${b.problems === 1 ? 'One row' : `${b.problems} rows`} can't be paid`}
                  message="Remove them on your computer, under Pay people. Then approve the rest here." />
        </View>
      ) : ready && b.created_by ? (
        <Text variant="callout" tone="muted" style={{marginTop: 14}}>
          {b.source === 'api' ? 'Prepared by your own software' : `Prepared by ${b.created_by}`}, {relativeTime(b.created_at)}. If you
          don't know this list, throw it away and change your PIN.
        </Text>
      ) : null}
      <Section title="Who gets what">
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {items.map((i, n) => (
            <View key={i.id}>
              {n ? <Divider inset={56} /> : null}
              <ListItem title={i.name || 'No name'} left={<Avatar name={i.name || '?'} />}
                        subtitle={i.reason ?? (i.match === 'different' ? `The account belongs to ${i.found ?? 'someone else'}`
                          : `${i.bank_name} ending ${i.account_last4}${i.match === 'close' ? ', name is close' : ''}`)}
                        right={(
                          <View style={{alignItems: 'flex-end'}}>
                            <Text variant="subhead">{formatMinor(i.amount, b.currency)}</Text>
                            {ITEM_WORD[i.status] || i.match === 'different' ? (
                              <Text variant="caption" tone={i.status === 'paid' ? 'success' : i.status === 'queued' || i.status === 'sent' ? 'muted' : 'danger'}>
                                {ITEM_WORD[i.status] ?? 'Check this'}
                              </Text>
                            ) : null}
                          </View>
                        )} />
            </View>
          ))}
        </Card>
      </Section>
    </Screen>
  );
}
