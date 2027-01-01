import React, {useEffect, useRef, useState} from 'react';
import {Pressable, ScrollView, View} from 'react-native';
import {config} from '../../config';
import type {Quote} from '../../api/client';
import {AmountKey, fromMinor, pressKey, toMinor} from '../../lib/amountInput';
import {uuidv4} from '../../lib/bytes';
import {CURRENCIES, formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Avatar, Banner, Button, Card, Divider, ListItem, Row, Screen, Sheet, Text, TextField} from '../../ui/components';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {Recipient, RecipientPicker} from './RecipientPicker';
import {SuccessView} from './SuccessView';

type Step = 'recipient' | 'amount' | 'review' | 'done';

/** Send money: recipient -> amount (optionally cross-currency with a live rate lock) -> review -> biometric -> done. */
export function SendScreen({navigation, route}: MainScreenProps<'Send'>): React.JSX.Element {
  const t = useTheme();
  const {api, me, refresh} = useApp();
  const confirmPay = useConfirm();
  const [step, setStep] = useState<Step>('recipient');
  const [to, setTo] = useState<Recipient | null>(null);
  const [payCcy, setPayCcy] = useState(config.defaultCurrency);
  const [recvCcy, setRecvCcy] = useState(config.defaultCurrency);
  const [amount, setAmount] = useState(route.params?.amount ? fromMinor(route.params.amount, config.defaultCurrency) : '0');
  const [memo, setMemo] = useState('');
  const [quote, setQuote] = useState<Quote | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [picker, setPicker] = useState<'pay' | 'recv' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = useRef(uuidv4()); // one Idempotency-Key per payment attempt, reused on retry

  const invite = to?.invitePhone;
  const cross = payCcy !== recvCcy && !invite;
  const minor = toMinor(amount, recvCcy);
  const wallet = me?.accounts.find(a => a.kind === 'USER_WALLET' && a.currency === payCcy);
  const debit = cross ? quote?.sell_amount ?? 0 : minor;
  const insufficient = !!wallet && debit > wallet.balance;

  useEffect(() => {
    if (!quote) {
      return;
    }
    const tick = () => setSecondsLeft(Math.max(0, Math.round((Date.parse(quote.expires_at) - Date.now()) / 1000)));
    tick();
    const h = setInterval(tick, 500);
    return () => clearInterval(h);
  }, [quote]);

  async function fetchQuote(): Promise<Quote | null> {
    if (!cross || minor <= 0) {
      setQuote(null);
      return null;
    }
    try {
      const q = await api.quote({sell_currency: payCcy, buy_currency: recvCcy, buy_amount: minor});
      setQuote(q);
      return q;
    } catch (e) {
      setError(errorText(e));
      return null;
    }
  }

  async function toReview(): Promise<void> {
    setError(null);
    if (cross && !(await fetchQuote())) {
      return;
    }
    key.current = uuidv4();
    setStep('review');
  }

  async function confirm(): Promise<void> {
    if (!to) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      let q = quote;
      if (cross && (!q || secondsLeft <= 1)) {
        q = await fetchQuote(); // rate lock expired while reviewing: re-lock transparently
        key.current = uuidv4();
        if (!q) {
          return;
        }
      }
      if (invite) {
        await api.withStepUp(confirmPay({title: `Send to ${to.display_name}`, amount: minor, currency: recvCcy}),
          tok => api.sendToPhone(invite, minor, recvCcy, memo, key.current, tok));
        void refresh();
        setStep('done');
        return;
      }
      await api.withStepUp(confirmPay({title: `Send to ${to.display_name}`, avatar: to.display_name,
        amount: cross && q ? q.sell_amount : minor, currency: payCcy}), tok => api.transfer({to_handle: to.handle, currency: payCcy,
        amount: cross && q ? q.sell_amount : minor, quote_id: cross ? q?.id : undefined, memo}, key.current, tok));
      void refresh();
      setStep('done');
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  if (step === 'done' && to) {
    return (
      <Screen scroll={false}>
        <SuccessView title={`Sent to ${to.display_name}`} amount={formatMinor(minor, recvCcy)}
                     subtitle={invite ? 'We sent them an SMS. The money lands when they join with this number, or comes back to you in 7 days.'
                       : memo ? `“${memo}”` : undefined} onDone={() => navigation.goBack()}
                     secondary={{label: 'Send another', onPress: () => {
                       setAmount('0');
                       setMemo('');
                       setStep('amount');
                     }}} />
      </Screen>
    );
  }

  if (step === 'recipient') {
    return (
      <Screen title="Send money" onBack={() => navigation.goBack()}>
        <RecipientPicker invite initial={route.params?.handle} onPick={e => {
          setTo(e);
          setStep('amount');
        }} />
        <Card padded={false} style={{paddingHorizontal: 16, marginTop: 18}}>
          <ListItem title="To a bank account" subtitle="Also telebirr and M-PESA" chevron testID="send-to-bank"
                    left={<Avatar name="bank" icon="bank" />} onPress={() => navigation.replace('ToBank')} />
        </Card>
      </Screen>
    );
  }

  const header = to ? (
    <Pressable onPress={() => setStep('recipient')} accessibilityRole="button" accessibilityLabel="Change recipient">
      <Row gap={10} style={{alignSelf: 'center', backgroundColor: t.c.surfaceAlt, borderRadius: 999, padding: 6, paddingRight: 14}}>
        <Avatar name={to.display_name} size={30} />
        <Text variant="callout">{to.display_name}</Text>
      </Row>
    </Pressable>
  ) : null;

  return (
    <Screen title={step === 'review' ? 'Review' : 'Amount'} onBack={() => setStep(step === 'review' ? 'amount' : 'recipient')}
            scroll={step === 'review'}
            footer={step === 'amount' ? (
              <Button title="Continue" disabled={minor <= 0 || (insufficient && !cross)} onPress={toReview} />
            ) : (
              <Button title={`Send ${formatMinor(minor, recvCcy)}`} icon="lock" loading={busy} onPress={confirm} />
            )}>
      {step === 'amount' ? (
        <View style={{flex: 1, justifyContent: 'space-between'}}>
          <View style={{gap: 6}}>
            {header}
            <AmountDisplay value={amount} currency={recvCcy} onCurrencyPress={() => setPicker('recv')}
                           caption={wallet ? `${formatMinor(wallet.balance, payCcy)} available in ${payCcy}` : undefined} />
            {invite ? null : cross ? (
              <Text variant="caption" tone="muted" center>
                Paid from your {payCcy} wallet at the mid-market rate.
                <Text variant="caption" tone="primary" onPress={() => setPicker('pay')}> Change</Text>
              </Text>
            ) : (
              <Pressable onPress={() => setPicker('pay')} style={{alignSelf: 'center'}}>
                <Text variant="caption" tone="primary">Pay from another currency</Text>
              </Pressable>
            )}
            {insufficient && !cross ? <Text variant="caption" tone="danger" center>Not enough in your {payCcy} wallet</Text> : null}
          </View>
          <Keypad currency={recvCcy} onKey={(k: AmountKey) => setAmount(a => pressKey(a, k, recvCcy))} />
        </View>
      ) : (
        <View style={{gap: 16}}>
          <Card>
            <Row gap={12}>
              {to ? <Avatar name={to.display_name} size={48} /> : null}
              <View style={{flex: 1}}>
                <Text variant="subhead">{to?.display_name}</Text>
                <Text variant="caption" tone="muted">{invite ? 'Gets an SMS, then joins to collect it' : `@${to?.handle}`}</Text>
              </View>
            </Row>
            <Divider />
            <ReviewLine label="They receive" value={formatMinor(minor, recvCcy)} strong />
            {cross && quote ? (
              <>
                <ReviewLine label="Exchange rate" value={`1 ${payCcy} = ${Number(quote.mid_rate).toFixed(4)} ${recvCcy}`} />
                <ReviewLine label={`Fee (${quote.fee_bps / 100}%)`} value={formatMinor(quote.fee_amount, payCcy)} />
                <ReviewLine label="You pay" value={formatMinor(quote.sell_amount, payCcy)} strong />
                <Text variant="caption" tone={secondsLeft > 5 ? 'success' : 'warning'} style={{marginTop: 6}}>
                  Rate locked for {secondsLeft}s{secondsLeft <= 1 ? ' and refreshed when you send' : ''}
                </Text>
              </>
            ) : <ReviewLine label="Fee" value="Free" />}
          </Card>
          <TextField label="Note (optional)" placeholder="What's it for?" value={memo} onChangeText={setMemo}
                     maxLength={140} />
        </View>
      )}
      {error ? <Banner tone="danger" title="Payment not sent" message={error} /> : null}
      <Sheet visible={picker !== null} onClose={() => setPicker(null)}
             title={picker === 'pay' ? 'Pay from' : 'They receive in'}>
        <ScrollView style={{maxHeight: 360}}>
          {CURRENCIES.map(c => {
            const w = me?.accounts.find(a => a.kind === 'USER_WALLET' && a.currency === c);
            return (
              <Pressable key={c} onPress={() => {
                if (picker === 'pay') {
                  setPayCcy(c);
                } else {
                  setRecvCcy(c);
                  setAmount('0');
                }
                setQuote(null);
                setPicker(null);
              }} style={{paddingVertical: 14, flexDirection: 'row', alignItems: 'center'}}>
                <Text variant="subhead" style={{flex: 1}}>{c}</Text>
                {w ? <Text variant="callout" tone="muted">{formatMinor(w.balance, c)}</Text> : null}
              </Pressable>
            );
          })}
        </ScrollView>
      </Sheet>
    </Screen>
  );
}

function ReviewLine({label, value, strong}: {label: string; value: string; strong?: boolean}): React.JSX.Element {
  return (
    <Row style={{justifyContent: 'space-between', paddingTop: 12}}>
      <Text variant="callout" tone="muted">{label}</Text>
      <Text variant={strong ? 'subhead' : 'callout'}>{value}</Text>
    </Row>
  );
}
