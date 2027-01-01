import React, {useEffect, useMemo, useRef, useState} from 'react';
import {TextInput, View} from 'react-native';
import {MerchantPublic} from '../../api/client';
import {uuidv4} from '../../lib/bytes';
import {pressKey, toMinor} from '../../lib/amountInput';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Avatar, Banner, Button, Card, Chip, Pill, Row, Screen, Text, TextField} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';

const CATEGORY_LABEL: Record<string, string> = {retail: 'Shop', food: 'Food & drink', transport: 'Transport',
  utilities: 'Utilities', services: 'Services', online: 'Online store', other: 'Business'};

/** Telebirr "Buy goods": type the merchant's 6-digit short code, check the name, enter the amount, PIN. */
export function PayMerchantScreen({navigation, route}: MainScreenProps<'PayMerchant'>): React.JSX.Element {
  const t = useTheme();
  const {api, me} = useApp();
  const confirm = useConfirm();
  const wallets = useMemo(() => (me?.accounts ?? []).filter(a => a.kind === 'USER_WALLET'), [me]);
  const [code, setCode] = useState(route.params?.shortCode ?? '');
  const [merchant, setMerchant] = useState<MerchantPublic | null>(null);
  const [looking, setLooking] = useState(false);
  const [currency, setCurrency] = useState(wallets.find(w => w.currency === 'ETB')?.currency
    ?? wallets[0]?.currency ?? 'ETB');
  const [amount, setAmount] = useState('0');
  const [reference, setReference] = useState('');
  const [step, setStep] = useState<'code' | 'amount' | 'review'>('code');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = useRef(uuidv4());
  const input = useRef<TextInput>(null);
  const minor = toMinor(amount, currency);
  const balance = wallets.find(w => w.currency === currency)?.balance ?? 0;

  useEffect(() => {
    if (code.length !== 6) {
      setMerchant(null);
      return;
    }
    let live = true;
    setLooking(true);
    setError(null);
    api.lookupMerchant(code).then(m => live && setMerchant(m)).catch(e => live && setError(errorText(e)))
      .finally(() => live && setLooking(false));
    return () => {
      live = false;
    };
  }, [api, code]);

  async function pay(): Promise<void> {
    if (!merchant) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const body = {short_code: merchant.short_code, amount: minor, currency, reference: reference.trim()};
      const payment = await api.withStepUp(confirm({title: `Pay ${merchant.name}`, amount: minor, currency,
        avatar: merchant.name, subtitle: `Merchant ${merchant.short_code}`}),
      tok => api.buyGoods(body, key.current, tok));
      navigation.replace('Receipt', {payment});
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  const merchantCard = merchant ? (
    <Card style={{flexDirection: 'row', alignItems: 'center', gap: 14}}>
      <Avatar name={merchant.name} size={48} />
      <View style={{flex: 1}}>
        <Row gap={6}>
          <Text variant="subhead" numberOfLines={1} style={{flexShrink: 1}}>{merchant.name}</Text>
          {merchant.verified ? <Icon name="check" size={16} color={t.c.success} strokeWidth={2.6} /> : null}
        </Row>
        <Text variant="caption" tone="muted">{CATEGORY_LABEL[merchant.category] ?? 'Business'}, {merchant.short_code}</Text>
      </View>
      {step !== 'code' ? <Text variant="callout" tone="primary" onPress={() => setStep('code')}>Change</Text> : null}
    </Card>
  ) : null;

  if (step === 'code') {
    return (
      <Screen title="Pay merchant" onBack={() => navigation.goBack()} footer={(
        <Button title="Continue" disabled={!merchant} onPress={() => setStep('amount')} />
      )}>
        <Text variant="body" tone="muted">Enter the 6-digit merchant code shown at the till or on the sticker.</Text>
        <View style={{marginTop: 26, marginBottom: 20}}>
          <View style={{flexDirection: 'row', gap: 8, justifyContent: 'center'}}
                onTouchEnd={() => input.current?.focus()}>
            {Array.from({length: 6}, (_, i) => (
              <View key={i} style={{width: 46, height: 60, borderRadius: 14, alignItems: 'center',
                justifyContent: 'center', backgroundColor: t.c.surface, borderWidth: i === code.length ? 2 : 1.5,
                borderColor: error ? t.c.danger : i === code.length ? t.c.accent : t.c.border}}>
                <Text variant="title">{code[i] ?? ''}</Text>
              </View>
            ))}
          </View>
          <TextInput ref={input} value={code} autoFocus keyboardType="number-pad" maxLength={6}
                     accessibilityLabel="Merchant code" onChangeText={v => setCode(v.replace(/\D/g, '').slice(0, 6))}
                     style={{position: 'absolute', opacity: 0, width: 1, height: 1}} />
        </View>
        {looking ? <Text variant="callout" tone="muted" center>Looking up merchant…</Text> : null}
        {merchantCard}
        {error ? <Banner tone="danger" title={error} /> : null}
        <View style={{flexDirection: 'row', gap: 10, marginTop: 26, alignItems: 'flex-start'}}>
          <Icon name="shield" size={18} color={t.c.textMuted} />
          <Text variant="caption" tone="muted" style={{flex: 1}}>
            Always check the business name before paying. Merchants never need your PIN.
          </Text>
        </View>
      </Screen>
    );
  }

  if (step === 'amount') {
    return (
      <Screen title="Amount" onBack={() => setStep('code')} scroll={false} footer={(
        <Button title="Review" disabled={minor <= 0} onPress={() => setStep('review')} />
      )}>
        {merchantCard}
        {wallets.length > 1 ? (
          <Row gap={8} style={{marginTop: 14, justifyContent: 'center'}}>
            {wallets.map(w => <Chip key={w.currency} label={w.currency} active={w.currency === currency}
                                    onPress={() => setCurrency(w.currency)} />)}
          </Row>
        ) : null}
        <View style={{flex: 1, justifyContent: 'center'}}>
          <AmountDisplay value={amount} currency={currency} />
          <Text variant="caption" tone={minor > balance ? 'danger' : 'muted'} center style={{marginTop: 6}}>
            Balance {formatMinor(balance, currency)}
          </Text>
        </View>
        <Keypad currency={currency} onKey={k => setAmount(a => pressKey(a, k, currency))} />
      </Screen>
    );
  }

  return (
    <Screen title="Review" onBack={() => setStep('amount')} footer={(
      <Button title={`Pay ${formatMinor(minor, currency)}`} onPress={pay} loading={busy} size="lg" />
    )}>
      <View style={{alignItems: 'center', marginVertical: 18}}>
        <Text variant="callout" tone="muted">You're paying</Text>
        <Text variant="display" style={{marginTop: 4}}>{formatMinor(minor, currency)}</Text>
        <Pill label="No fee for you" tone="success" icon="check" />
      </View>
      {merchantCard}
      <View style={{height: 14}} />
      <TextField label="Reference (optional)" value={reference} onChangeText={setReference} maxLength={80}
                 placeholder="Order number, table, invoice…" icon="receipt" accessibilityLabel="Reference" />
      {error ? <View style={{marginTop: 14}}><Banner tone="danger" title={error} /></View> : null}
    </Screen>
  );
}
