/** One transaction as a receipt: what happened, with whom, what it cost, and a number to quote. */
import React, {useCallback, useEffect, useState} from 'react';
import {Share, useWindowDimensions, View} from 'react-native';
import type {TransactionDetail} from '../api/client';
import {kindMeta} from '../lib/format';
import {formatMinor} from '../lib/money';
import {receiptLines} from '../lib/receipt';
import type {MainScreenProps} from '../navigation/types';
import {useApp} from '../state/AppContext';
import {Avatar, Banner, Button, Card, Divider, Pill, Row, Screen, Skeleton, Text} from '../ui/components';
import {Hem} from '../ui/Weave';
import {errorText} from './errors';

export function TransactionDetailScreen({route, navigation}: MainScreenProps<'TransactionDetail'>): React.JSX.Element {
  const {api, onEvent} = useApp();
  const {width} = useWindowDimensions();
  const [tx, setTx] = useState<TransactionDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const id = route.params.entryId;

  const load = useCallback(() => {
    api.transaction(id).then(setTx).catch(e => setError(errorText(e)));
  }, [api, id]);
  useEffect(load, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'resync' || ((e.event === 'bank_transfer.paid' || e.event === 'bank_transfer.returned') && e.data.entry_id === id)) {
      load();
    }
  }), [onEvent, load, id]);

  const wallet = tx?.legs.find(l => l.account_kind === 'USER_WALLET') ?? tx?.legs[0];
  const incoming = (wallet?.amount ?? 0) > 0;
  const cp = tx?.counterparty;
  const person = !!cp?.handle && !cp.merchant && !cp.biller && !cp.agent && !cp.bank;
  const lines = tx ? receiptLines(tx) : [];
  const amount = wallet ? `${incoming ? '+' : ''}${formatMinor(wallet.amount, wallet.currency)}` : '';

  return (
    <Screen onBack={() => navigation.goBack()} title="Receipt">
      {error ? <Banner tone="danger" title="Couldn't load this transaction" message={error} /> : null}
      {error && !tx ? null : (
        <Card padded={false} style={{overflow: 'hidden'}}>
          <Hem seed={id} width={width - 40} />
          <View style={{alignItems: 'center', paddingTop: 24, paddingBottom: 18, paddingHorizontal: 20, gap: 8}}>
            {tx ? <Avatar name={cp?.display_name || tx.kind} size={60}
                          icon={person || cp?.merchant || cp?.app ? undefined : kindMeta(tx.kind).icon} />
              : <Skeleton width={60} height={60} radius={30} />}
            {tx ? (
              <>
                <Text variant="display" tone={incoming ? 'success' : undefined} testID="receipt-amount">{amount}</Text>
                {tx.kind === 'BANK_TRANSFER' ? (
                  <View style={{alignSelf: 'center'}} testID="receipt-progress">
                    {tx.progress === 'on_the_way' ? <Pill label="On its way" tone="info" icon="clock" />
                      : tx.progress === 'returned' ? <Pill label="Came back to your wallet" tone="warning" icon="undo" />
                        : <Pill label="Arrived" tone="success" icon="check" />}
                  </View>
                ) : null}
              </>
            ) : <Skeleton width={180} height={40} />}
          </View>
          <View style={{paddingHorizontal: 20, paddingBottom: 6}}>
            {lines.map(([label, value]) => (
              <View key={label}>
                <Divider />
                <Row gap={18} style={{paddingVertical: 13, justifyContent: 'space-between', alignItems: 'flex-start'}}>
                  <Text variant="callout" tone="muted">{label}</Text>
                  <Text variant="callout" selectable style={{flexShrink: 1, textAlign: 'right'}}>{value}</Text>
                </Row>
              </View>
            ))}
          </View>
        </Card>
      )}
      {tx ? (
        <View style={{gap: 10, marginTop: 20}}>
          <Button title="Share receipt" kind="secondary" icon="share" onPress={() => void Share.share({message:
            ['Bilyon receipt', amount.replace(/^[+-]/, ''), ...lines.map(([l, v]) => `${l}: ${v}`)].join('\n')}).catch(() => undefined)} />
          {person && !incoming ? (
            <Button title={`Send to ${cp?.display_name.split(' ')[0]} again`} kind="ghost"
                    onPress={() => navigation.navigate('Send', {handle: cp?.handle})} />
          ) : cp?.merchant && !incoming ? (
            <Button title="Something's wrong with this" kind="ghost" onPress={() => navigation.navigate('BusinessPayments')} />
          ) : null}
        </View>
      ) : null}
    </Screen>
  );
}
