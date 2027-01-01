/** The money this phone carries: how much is ready, what was paid and received by touch, and where each payment stands. */
import React, {useCallback, useEffect, useState} from 'react';
import {RefreshControl, View} from 'react-native';
import {dateLabel, relativeTime} from '../lib/format';
import {formatMinor, formatShort} from '../lib/money';
import {bytesToUuid, fromB64u} from '../lib/bytes';
import {parseSign1} from '../lib/cose';
import {SyncQueue} from '../offline/syncQueue';
import type {OfflineWallet} from '../offline/wallet';
import {useApp} from '../state/AppContext';
import {Avatar, Banner, Button, Card, Divider, EmptyState, HeroCard, ListItem, Row, Screen, Section, SkeletonList, Text}
  from '../ui/components';
import {useTheme} from '../ui/theme';
import {errorText} from './errors';
import {LoadSheet} from './touch/LoadSheet';
import {useOfflineWallet} from './touch/useWallet';

type State = 'settled' | 'waiting' | 'unconfirmed' | 'rejected';
const STATE: Record<State, {label: string; tone: 'muted' | 'warning' | 'danger'}> = {
  settled: {label: 'Settled', tone: 'muted'},
  waiting: {label: 'Settles when online', tone: 'muted'},
  unconfirmed: {label: 'Not confirmed', tone: 'warning'},
  rejected: {label: 'Refused', tone: 'danger'},
};

interface Line {
  key: string;
  title: string;
  at: number;
  amount: number;
  currency: string;
  state: State;
  reason?: string;
}

/** What the phone itself knows, newest first. The full history is under Activity once it has settled. */
function lines(w: OfflineWallet, names: Record<string, string>): Line[] {
  const sent: Line[] = w.vault.sentTokens().map(s => {
    const hash = SyncQueue.hashOf(s.bundle);
    const state = w.queue.stateOf(hash) ?? (s.receipt ? 'waiting' : 'unconfirmed');
    return {key: hash, title: s.receipt?.name ?? names[s.payeeId] ?? 'Payment', at: s.at, amount: -s.amount,
      currency: s.currency, state, reason: w.queue.reasonOf(hash)};
  });
  const got: Line[] = w.queue.received().map(e => {
    const p = parseSign1(fromB64u(e.bundle.token)).payload;
    const from = parseSign1(fromB64u(e.bundle.allowance)).payload.uid;
    const id = from instanceof Uint8Array ? bytesToUuid(from) : '';
    return {key: e.hash, title: e.from ?? names[id] ?? 'Touch payment', at: Number(p.iat), amount: Number(p.amt),
      currency: String(p.ccy), state: w.queue.stateOf(e.hash) ?? 'waiting', reason: w.queue.reasonOf(e.hash)};
  });
  return [...sent, ...got].sort((a, b) => b.at - a.at).slice(0, 40);
}

export function OfflineScreen({navigation}: {navigation: {navigate(name: never, params?: never): void}}): React.JSX.Element {
  const t = useTheme();
  const {contacts, refresh} = useApp();
  const {wallet, error, retry, bump} = useOfflineWallet();
  const [loading, setLoading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const names = Object.fromEntries(Object.entries(contacts).map(([handle, id]) => [id, `@${handle}`]));

  const sync = useCallback(async () => {
    if (!wallet) {
      return;
    }
    setSyncing(true);
    await wallet.sync(true).catch(() => undefined);
    await refresh().catch(() => undefined);
    setSyncing(false);
    bump();
  }, [wallet, refresh, bump]);
  useEffect(() => {
    void sync();
  }, [sync]);

  if (!wallet) {
    return (
      <Screen title="Offline money">
        {error ? <EmptyState icon="offline" title="Connect once to set this up" message={error} action="Try again" onAction={retry} />
          : <SkeletonList rows={4} />}
      </Screen>
    );
  }
  const {currency} = wallet.limits;
  const available = wallet.available(currency);
  const rows = lines(wallet, names);
  const soonest = wallet.vault.list().filter(a => a.expiresAt > wallet.now() && a.cap > a.spent)
    .sort((a, b) => a.expiresAt - b.expiresAt)[0];
  const waiting = wallet.queue.size;
  const open = rows.filter(r => r.state === 'unconfirmed').length;

  return (
    <Screen title="Offline money" refreshControl={<RefreshControl refreshing={syncing} onRefresh={sync} tintColor={t.c.accent} />}>
      <HeroCard seed="offline">
        <Text variant="callout" color={t.c.onHeroMuted}>Ready on this phone</Text>
        <Text variant="money" color={t.c.onHero} style={{marginTop: 4}} testID="offline-balance">{formatMinor(available, currency)}</Text>
        <Text variant="caption" color={t.c.onHeroMuted} style={{marginTop: 4, marginBottom: 16}}>
          {soonest ? `Good until ${dateLabel(new Date(soonest.expiresAt * 1000).toISOString())}. Then what's left goes back to your wallet.`
            : 'Load some to pay with no internet.'}
        </Text>
        <Row gap={10}>
          <Button title="Load money" size="md" tone="hero" onPress={() => setLoading(true)} style={{flex: 1}} testID="open-load" />
          <Button title="Touch to pay" size="md" kind="secondary" tone="hero" onPress={() => navigation.navigate('Pay' as never)}
                  style={{flex: 1}} />
        </Row>
      </HeroCard>
      {open ? (
        <Banner tone="warning" title={open === 1 ? 'One payment isn\'t confirmed' : `${open} payments aren't confirmed`}
                message="The phones parted before the other one said yes. If they did get it, it settles by itself. If not, the money comes back when it expires." />
      ) : null}
      {wallet.queue.deadLetters.length ? (
        <Banner tone="danger" title="A payment was refused when it reached us"
                message="No money moved for it. Open Help if you don't know why." />
      ) : null}
      <Section title="Paid and received by touch" action={waiting ? `Settle ${waiting} now` : undefined} onAction={sync}>
        {rows.length === 0 ? (
          <EmptyState icon="touch" title="Nothing yet" message="Payments you make or take by touching phones show up here straight away, even with no signal." />
        ) : (
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {rows.map((r, i) => (
              <View key={r.key}>
                {i ? <Divider inset={56} /> : null}
                <ListItem title={r.title} subtitle={relativeTime(new Date(r.at * 1000).toISOString())}
                          left={<Avatar name={r.title} />} right={(
                            <View style={{alignItems: 'flex-end'}}>
                              <Text variant="subhead" tone={r.amount > 0 ? 'success' : undefined}>
                                {r.amount > 0 ? '+' : ''}{formatShort(r.amount, r.currency)}</Text>
                              <Text variant="caption" tone={STATE[r.state].tone}>{STATE[r.state].label}</Text>
                            </View>
                          )} />
              </View>
            ))}
          </Card>
        )}
      </Section>
      <Section title="If you lose this phone">
        <Text tone="muted">
          Nobody can spend this money without your fingerprint, face or PIN. Freeze your wallet from any other phone or by
          calling us, and what wasn't spent comes back to you. The most a phone can ever carry is {formatShort(wallet.limits.total, currency)}.
        </Text>
      </Section>
      <LoadSheet wallet={wallet} visible={loading} onClose={() => setLoading(false)} onLoaded={() => {
        setLoading(false);
        bump();
      }} />
      {error ? <Banner tone="danger" title={errorText(error)} /> : null}
    </Screen>
  );
}
