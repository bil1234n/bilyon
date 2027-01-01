/**
 * The till. Type the amount, then the customer picks how to pay: touch phones, scan a code, approve on their own phone,
 * or, when their phone is off or at home, pay on this one. However they pay, the screen turns yellow when it's in.
 */
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {Pressable, StatusBar, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import type {MerchantPayment} from '../../api/client';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {config} from '../../config';
import {formatMinor, formatShort} from '../../lib/money';
import {paidSentence} from '../../lib/speech';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Button, Screen, Text, TextField} from '../../ui/components';
import {Icon, IconName} from '../../ui/Icon';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {QRCode} from '../../ui/QRCode';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {SPEAK_KEY, SpeakPreference} from '../touch/CollectPane';
import {Flood} from '../touch/Stage';
import {GuestFlow} from './GuestFlow';

type Step = 'amount' | 'how' | 'code' | 'push' | 'guest';

export function SaleScreen({navigation, route}: MainScreenProps<'Sale'>): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  const {api, onEvent, hardware, kv} = useApp();
  const {business, name, verified} = route.params;
  const currency = config.defaultCurrency;
  const [step, setStep] = useState<Step>('amount');
  const [text, setText] = useState('0');
  const [note, setNote] = useState('');
  const [phone, setPhone] = useState('');
  const [payment, setPayment] = useState<MerchantPayment | null>(null);
  const [paid, setPaid] = useState<{amount: number; from: string} | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const minor = toMinor(text, currency);
  const waiting = useRef<MerchantPayment | null>(null);
  waiting.current = payment;

  const celebrate = useCallback(async (amount: number, from: string) => {
    setPaid({amount, from});
    hardware.haptics.play('success');
    const lang = ((await kv.getItem(SPEAK_KEY)) ?? 'en') as SpeakPreference;
    if (lang !== 'off') {
      await hardware.voice?.speak(paidSentence(amount, currency, lang), lang).catch(() => false);
    }
  }, [hardware, kv, currency]);

  useEffect(() => onEvent(e => {
    if (e.event === 'merchant.payment_received' && waiting.current && e.data.payment_id === waiting.current.id) {
      void celebrate(Number(e.data.amount), String(e.data.customer ?? ''));
    }
  }), [onEvent, celebrate]);

  // Leaving with a payment still open cancels it, so nobody pays for a sale that is no longer on the screen.
  useEffect(() => () => {
    const p = waiting.current;
    if (p && p.status === 'pending') {
      void api.cancelCheckout(p.tx_ref, business).catch(() => undefined);
    }
  }, [api, business]);

  async function run(fn: () => Promise<void>): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const open = async (): Promise<MerchantPayment> => {
    const p = await api.createCheckout({amount: minor, currency, title: note.trim() || 'Paid at the till'}, business);
    setPayment(p);
    return p;
  };

  function again(): void {
    setPayment(null);
    setPaid(null);
    setText('0');
    setNote('');
    setPhone('');
    setStep('amount');
  }

  function back(): void {
    setError(null);
    if (step === 'amount') {
      navigation.goBack();
    } else if (step === 'how') {
      setStep('amount');
    } else {
      if (payment) {
        void api.cancelCheckout(payment.tx_ref, business).catch(() => undefined);
        setPayment(null);
      }
      setStep('how');
    }
  }

  if (step === 'guest' && !paid) {
    return <GuestFlow amount={minor} currency={currency} title={note.trim()} business={business} shop={name}
                      onCancel={() => setStep('how')} onPaid={g => void celebrate(g.amount, g.payment?.customer?.name ?? '')} />;
  }

  return (
    <View style={{flex: 1}}>
      <Screen title={step === 'amount' ? 'New sale' : formatMinor(minor, currency)} subtitle={step === 'amount' ? name : note || name}
              onBack={back} scroll={step === 'how' || step === 'push'} footer={step === 'amount' ? (
                <Button title="Next" disabled={minor <= 0} onPress={() => setStep('how')} testID="sale-next" />
              ) : step === 'push' ? (
                <Button title={payment ? 'Waiting for them…' : `Ask for ${formatShort(minor, currency)}`} loading={busy}
                        disabled={!!payment || phone.replace(/\D/g, '').length < 9} onPress={() => void run(async () => {
                          const p = payment ?? await open();
                          setPayment(await api.pushCheckout(p.tx_ref, phone, business));
                        })} />
              ) : undefined}>
        {step === 'amount' ? (
          <View style={{flex: 1, justifyContent: 'space-between'}}>
            <View style={{gap: 12, paddingTop: 12}}>
              <AmountDisplay value={text} currency={currency} />
              <TextField placeholder="What is it for? (optional)" value={note} onChangeText={setNote} maxLength={60}
                         autoCapitalize="sentences" accessibilityLabel="What is it for" />
            </View>
            <Keypad currency={currency} onKey={(k: AmountKey) => setText(v => pressKey(v, k, currency))} />
          </View>
        ) : step === 'how' ? (
          <View style={{gap: 12, paddingTop: 6}}>
            <Text variant="title" style={{marginBottom: 6}}>How are they paying?</Text>
            <Way icon="touch" title="Touch phones" text="Hold the phones together. Works without internet." strong
                 onPress={() => navigation.navigate('Touch', {collect: {cardId: business, amount: minor,
                   reference: note.trim() || undefined}})} />
            <Way icon="qr" title="Scan a code" text="They scan your screen with Bilyon." busy={busy} onPress={() => void run(async () => {
              await open();
              setStep('code');
            })} />
            <Way icon="phone" title="Ask on their phone" text="Type their number. They approve it there." onPress={() => setStep('push')} />
            <Way icon="face" title="Pay on this phone" text={verified ? 'Their phone is off or at home. They use their face or a code, and a PIN.'
              : 'Available once we\'ve checked your business.'} disabled={!verified} onPress={() => setStep('guest')} />
            {error ? <Text variant="callout" tone="danger">{error}</Text> : null}
          </View>
        ) : step === 'code' ? (
          <View style={{flex: 1, alignItems: 'center', justifyContent: 'center', gap: 18}}>
            <View style={{padding: 14, borderRadius: 24, backgroundColor: '#FFFFFF', borderWidth: 1, borderColor: t.c.border}}>
              <QRCode value={payment?.deep_link ?? ''} size={250} />
            </View>
            <Text variant="money">{formatMinor(minor, currency)}</Text>
            <Text tone="muted" center>Waiting for them to scan and confirm</Text>
          </View>
        ) : (
          <View style={{paddingTop: 10}}>
            <TextField label="Customer's phone number" value={phone} onChangeText={setPhone} keyboardType="phone-pad" autoFocus
                       editable={!payment} placeholder="0911 234 567" icon="phone" accessibilityLabel="Customer phone number" />
            <Text tone="muted">
              {payment ? 'It just popped up on their phone. They approve it with their fingerprint or PIN.'
                : 'We show the amount and your shop\'s name on their phone.'}
            </Text>
            {error ? <Text variant="callout" tone="danger" style={{marginTop: 10}}>{error}</Text> : null}
          </View>
        )}
      </Screen>
      <Flood on={!!paid} origin={300}>
        <StatusBar barStyle="dark-content" backgroundColor={t.c.primary} />
        <View style={{flex: 1, padding: 24, paddingTop: insets.top + 24, paddingBottom: insets.bottom + 18}} testID="sale-paid">
          <View style={{flex: 1, justifyContent: 'center', gap: 4}}>
            <Icon name="check" size={56} color={t.c.onPrimary} strokeWidth={2.6} />
            <Text variant="headline" color={t.c.onPrimary} style={{marginTop: 10}}>Paid</Text>
            <Text variant="money" color={t.c.onPrimary} style={{fontSize: 52, lineHeight: 62}} testID="sale-amount">
              {formatMinor(paid?.amount ?? 0, currency)}
            </Text>
            {paid?.from ? <Text variant="headline" color={t.c.onPrimary}>by {paid.from}</Text> : null}
          </View>
          <Pressable onPress={again} accessibilityRole="button" style={({pressed}) => ({height: 56, borderRadius: 28,
            alignItems: 'center', justifyContent: 'center', backgroundColor: pressed ? '#1D4033' : t.c.onPrimary})}>
            <Text variant="subhead" color="#FFFFFF">Next sale</Text>
          </Pressable>
          <Text variant="subhead" color={t.c.onPrimary} center onPress={() => navigation.goBack()} style={{paddingTop: 18}}>Close the till</Text>
        </View>
      </Flood>
    </View>
  );
}

function Way({icon, title, text, onPress, strong, busy, disabled}: {icon: IconName; title: string; text: string; onPress(): void;
  strong?: boolean; busy?: boolean; disabled?: boolean}): React.JSX.Element {
  const t = useTheme();
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={title} disabled={busy || disabled} onPress={onPress}
               style={({pressed}) => ({flexDirection: 'row', alignItems: 'center', gap: 16, padding: 18, borderRadius: t.radius.xl,
                 backgroundColor: strong ? (pressed ? t.c.primaryPressed : t.c.primary) : pressed ? t.c.border : t.c.surfaceAlt,
                 opacity: disabled ? 0.55 : 1})}>
      <Icon name={icon} size={32} color={strong ? t.c.onPrimary : t.c.accent} strokeWidth={1.8} />
      <View style={{flex: 1}}>
        <Text variant="subhead" color={strong ? t.c.onPrimary : undefined}>{title}</Text>
        <Text variant="callout" color={strong ? t.c.onPrimary : t.c.textMuted}>{text}</Text>
      </View>
      <Icon name="chevronRight" size={20} color={strong ? t.c.onPrimary : t.c.textFaint} />
    </Pressable>
  );
}
