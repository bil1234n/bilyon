import React, {useEffect, useRef, useState} from 'react';
import {Pressable, ScrollView, View} from 'react-native';
import {config} from '../../config';
import type {Quote} from '../../api/client';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {uuidv4} from '../../lib/bytes';
import {CURRENCIES, formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Banner, Button, Card, IconButton, Row, Screen, Sheet, Text} from '../../ui/components';
import {Keypad} from '../../ui/Keypad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {SuccessView} from './SuccessView';

/** Convert between your own wallets at the live mid-market rate with a transparent fee and a TTL rate lock. */
export function ConvertScreen({navigation}: MainScreenProps<'Convert'>): React.JSX.Element {
  const t = useTheme();
  const {api, me, refresh, hardware} = useApp();
  const confirm = useConfirm();
  const [from, setFrom] = useState(config.defaultCurrency);
  const [to, setTo] = useState('EUR');
  const [amount, setAmount] = useState('0');
  const [quote, setQuote] = useState<Quote | null>(null);
  const [left, setLeft] = useState(0);
  const [picker, setPicker] = useState<'from' | 'to' | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = useRef(uuidv4());
  const minor = toMinor(amount, from);
  const wallet = me?.accounts.find(a => a.kind === 'USER_WALLET' && a.currency === from);

  // Live quote while typing (debounced); each quote carries its own lock window.
  useEffect(() => {
    setQuote(null);
    if (minor <= 0 || from === to) {
      return;
    }
    const h = setTimeout(() => {
      api.quote({sell_currency: from, buy_currency: to, sell_amount: minor}).then(q => {
        setQuote(q);
        key.current = uuidv4();
      }).catch(e => setError(errorText(e)));
    }, 400);
    return () => clearTimeout(h);
  }, [api, from, to, minor]);

  useEffect(() => {
    if (!quote) {
      return;
    }
    const tick = () => setLeft(Math.max(0, Math.round((Date.parse(quote.expires_at) - Date.now()) / 1000)));
    tick();
    const h = setInterval(tick, 500);
    return () => clearInterval(h);
  }, [quote]);

  if (done && quote) {
    return (
      <Screen scroll={false}>
        <SuccessView title="Converted" amount={formatMinor(quote.buy_amount, to)}
                     subtitle={`from ${formatMinor(quote.sell_amount, from)}`} onDone={() => navigation.goBack()} />
      </Screen>
    );
  }

  return (
    <Screen title="Convert" onBack={() => navigation.goBack()} scroll={false}
            footer={<Button title={quote ? `Convert at this rate (${left} s)` : 'Convert'} disabled={!quote || left <= 0 ||
              (!!wallet && minor > wallet.balance)} loading={busy} onPress={async () => {
              if (!quote) {
                return;
              }
              setBusy(true);
              setError(null);
              try {
                await api.withStepUp(confirm({title: 'Convert currency'}), tok => api.executeQuote(quote.id, key.current, tok));
                void refresh();
                setDone(true);
              } catch (e) {
                setError(errorText(e));
              } finally {
                setBusy(false);
              }
            }} />}>
      <View style={{flex: 1, justifyContent: 'space-between'}}>
        <View style={{gap: 10}}>
          <Card>
            <Row>
              <Pressable onPress={() => setPicker('from')} style={{flex: 1}}>
                <Text variant="caption" tone="muted">You convert</Text>
                <Text variant="title">{amount === '0' ? '0' : amount} <Text variant="headline" tone="primary">{from} ▾</Text></Text>
                <Text variant="caption" tone={wallet && minor > wallet.balance ? 'danger' : 'faint'}>
                  {wallet ? `${formatMinor(wallet.balance, from)} available` : 'No wallet yet'}
                </Text>
              </Pressable>
              <IconButton icon="swap" label="Swap currencies" onPress={() => {
                setFrom(to);
                setTo(from);
                setAmount('0');
              }} />
            </Row>
          </Card>
          <Card>
            <Pressable onPress={() => setPicker('to')}>
              <Text variant="caption" tone="muted">You get</Text>
              <Text variant="title">{quote ? formatMinor(quote.buy_amount, to) : '—'} <Text variant="headline"
                                                                                         tone="primary">{to} ▾</Text></Text>
              {quote ? (
                <Text variant="caption" tone="faint">
                  1 {from} = {Number(quote.mid_rate).toFixed(4)} {to}. Fee {formatMinor(quote.fee_amount, from)}
                  {' '}({quote.fee_bps / 100}%)
                </Text>
              ) : <Text variant="caption" tone="faint">Mid-market rate, no markup</Text>}
            </Pressable>
          </Card>
          {error ? <Banner tone="danger" title="Couldn't convert" message={error} /> : null}
        </View>
        <Keypad currency={from} onKey={(k: AmountKey) => setAmount(a => pressKey(a, k, from))} />
      </View>
      <Sheet visible={picker !== null} onClose={() => setPicker(null)} title={picker === 'from' ? 'Convert from' : 'Convert to'}>
        <ScrollView style={{maxHeight: 360}}>
          {CURRENCIES.filter(c => c !== (picker === 'from' ? to : from)).map(c => (
            <Pressable key={c} onPress={() => {
              if (picker === 'from') {
                setFrom(c);
                setAmount('0');
              } else {
                setTo(c);
              }
              setPicker(null);
            }} style={{paddingVertical: 14, borderBottomWidth: 1, borderBottomColor: t.c.border}}>
              <Text variant="subhead">{c}</Text>
            </Pressable>
          ))}
        </ScrollView>
      </Sheet>
    </Screen>
  );
}
