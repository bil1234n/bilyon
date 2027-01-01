/**
 * The customer's part, on the seller's phone: their number, a check that it's really them (face or a code by SMS), and
 * a PIN that only works for this. The digits on the keypad move every time, the screen can't be recorded, and what is
 * typed is encrypted to Bilyon before it leaves this file. The seller's app learns one thing: paid, or not.
 */
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {Linking, Pressable, StatusBar, View} from 'react-native';
import {ApiError, GuestPayment, GuestStart} from '../../api/client';
import {groupNational, nationalDigits} from '../../auth/deviceStore';
import {checkSealKey, sealForServer} from '../../guest/seal';
import {formatMinor, formatShort} from '../../lib/money';
import {useApp} from '../../state/AppContext';
import {Button, Text} from '../../ui/components';
import {Icon, IconName} from '../../ui/Icon';
import {OtpInput} from '../../ui/OtpInput';
import {DigitGrid, PinPad, shuffledDigits} from '../../ui/PinPad';
import {useTheme} from '../../ui/theme';
import {AuthShell, PadLink} from '../auth/AuthShell';
import {errorText} from '../errors';

type Step = 'number' | 'check' | 'face' | 'code' | 'pin' | 'done';

export function GuestFlow({amount, currency, title, business, till, shop, onPaid, onCancel}: {amount: number;
  currency: string; title?: string; /** The shop whose till this is, or a till number typed by the customer. */
  business?: string; till?: string; shop: string; onPaid(p: GuestPayment): void; onCancel(): void}): React.JSX.Element {
  const t = useTheme();
  const {api, hardware, offline} = useApp();
  const [step, setStep] = useState<Step>('number');
  const [digits, setDigits] = useState('');
  const [guest, setGuest] = useState<GuestStart | null>(null);
  const [sealKey, setSealKey] = useState<Uint8Array | null>(null);
  const [code, setCode] = useState('');
  const [devCode, setDevCode] = useState<string | null>(null);
  const [testCode, setTestCode] = useState(false);
  const [checkId, setCheckId] = useState<{id: string; simulated: boolean} | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [order, setOrder] = useState(shuffledDigits);
  const alive = useRef(true);

  useEffect(() => {
    hardware.guard.protectScreen(true);
    return () => {
      alive.current = false;
      hardware.guard.protectScreen(false);
    };
  }, [hardware]);

  const attempt = useCallback(async (fn: () => Promise<void>): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      if (alive.current) {
        setError(errorText(e));
        if (e instanceof ApiError && (e.code === 'GUEST_EXPIRED' || Number(e.detail.tries_left) === 0)) {
          setStep('done');
        }
      }
    } finally {
      if (alive.current) {
        setBusy(false);
      }
    }
  }, []);

  const start = (): Promise<void> => attempt(async () => {
    const g = await api.guestStart({phone: `+251${digits}`, amount, currency, title, business, till});
    setSealKey(checkSealKey(g.seal_key, g.seal_cert, (await offline()).server));
    setGuest(g);
    setStep(g.checks.length > 1 ? 'check' : 'code');
    if (g.checks.length === 1) {
      await sendCode(g.id);
    }
  });

  async function sendCode(id: string): Promise<void> {
    const r = await api.guestCode(id);
    setDevCode(r.dev_code ?? null);
    setTestCode(!!r.test_code);
    setCode('');
    setStep('code');
  }

  const startFace = (): Promise<void> => attempt(async () => {
    if (!guest) {
      return;
    }
    const c = await api.guestFace(guest.id);
    setCheckId({id: c.id, simulated: c.simulated});
    setStep('face');
    if (c.url) {
      await Linking.openURL(c.url); // the ID service's own page: we never see the camera picture
    }
  });

  // The browser finishes the check; ask until it has.
  useEffect(() => {
    if (step !== 'face' || !guest || checkId?.simulated) {
      return;
    }
    const timer = setInterval(() => {
      api.guest(guest.id).then(g => g.checked && setStep('pin')).catch(() => undefined);
    }, 2000);
    return () => clearInterval(timer);
  }, [step, guest, checkId, api]);

  const pay = (pin: string): Promise<void> => attempt(async () => {
    if (!guest || !sealKey) {
      return;
    }
    const r = await api.guestConfirm(guest.id, sealForServer({pin, code}, sealKey, guest.id));
    hardware.haptics.play('success');
    onPaid(r);
  });

  const valid = /^[79]\d{8}$/.test(digits);
  const bill = `${formatMinor(amount, currency)} to ${shop}`;
  const back = step === 'number' || step === 'done' ? onCancel : () => {
    setError(null);
    setStep(step === 'check' ? 'number' : guest && guest.checks.length > 1 ? 'check' : 'number');
  };

  if (step === 'number') {
    return (
      <AuthShell onBack={back} title="Your phone number" message={`You're paying ${bill}. This is your own number, not the shop's.`}
                 seed={shop} pad={<DigitGrid tone="hero" order={order} highlight={false} deleteLabel="Delete number"
                                             onDigit={d => setDigits(v => nationalDigits((v + d).replace(/^0/, '')))}
                                             onDelete={() => setDigits(v => v.slice(0, -1))} />}
                 action={<Button title="Continue" tone="hero" loading={busy} disabled={!valid} onPress={() => void start()}
                                 testID="guest-continue" />}>
        <View style={{flexDirection: 'row', marginTop: 26, paddingBottom: 12, borderBottomWidth: 2,
          borderBottomColor: valid ? t.c.primary : '#3B6B59'}}>
          <Text variant="money" color={t.c.onHeroMuted} style={{fontSize: 27, lineHeight: 36}}>+251</Text>
          <Text variant="money" color={digits ? t.c.onHero : '#5C8A78'} testID="guest-number"
                style={{fontSize: 27, lineHeight: 36, marginLeft: 12}}>{groupNational(digits) || '91 234 5678'}</Text>
        </View>
        <Problem text={error} />
      </AuthShell>
    );
  }

  if (step === 'done') {
    return (
      <View style={{flex: 1, backgroundColor: t.c.hero, padding: 24, justifyContent: 'center', gap: 12}}>
        <StatusBar barStyle="light-content" backgroundColor={t.c.hero} />
        <Icon name="alert" size={44} color={t.c.primary} />
        <Text variant="title" color={t.c.onHero}>Not paid</Text>
        <Text color={t.c.onHeroMuted}>{error ?? 'This payment ran out.'} If this was your number, we've sent you an SMS about it.</Text>
        <Button title="Give the phone back" tone="hero" style={{marginTop: 16}} onPress={onCancel} />
      </View>
    );
  }

  if (step === 'check') {
    return (
      <AuthShell onBack={back} title="Show that it's you" message={`Then you'll enter your PIN to pay ${bill}.`} seed={shop}>
        <View style={{gap: 12, marginTop: 28}}>
          <Way icon="face" title="Look at the camera" text="The national ID service checks your face or fingerprint. The shop never sees it."
               busy={busy} onPress={() => void startFace()} />
          <Way icon="bell" title="Text me a code" text="If your phone is with you but has no internet." busy={busy}
               onPress={() => void attempt(async () => {
                 if (guest) {
                   await sendCode(guest.id);
                 }
               })} />
        </View>
        <Problem text={error} />
      </AuthShell>
    );
  }

  if (step === 'face') {
    return (
      <AuthShell onBack={back} title="Look at the camera" seed={shop}
                 message={checkId?.simulated ? 'This is a demo, so there is no real camera check.'
                   : 'Finish the check on the page that just opened, then come back here.'}
                 pad={checkId?.simulated ? (
                   <Button title="Pretend my face matched" tone="hero" loading={busy} testID="guest-face-ok"
                           onPress={() => void attempt(async () => {
                             await api.simulatedFace(checkId.id, `face:+251${digits}`);
                             setStep('pin');
                           })} />
                 ) : undefined}>
        <View style={{alignItems: 'center', marginTop: 40}}>
          <View style={{width: 190, height: 230, borderRadius: 95, borderWidth: 3, borderColor: t.c.primary,
            alignItems: 'center', justifyContent: 'center'}}>
            <Icon name="face" size={96} color={t.c.onHeroMuted} strokeWidth={1.2} />
          </View>
        </View>
        <Problem text={error} />
      </AuthShell>
    );
  }

  if (step === 'code') {
    return (
      <AuthShell onBack={back} title="Enter the code" seed={shop}
                 message={testCode ? 'This is a test system, so no SMS was sent. Type the test code.'
                   : `If +251 ${groupNational(digits)} can pay this way, we've just texted it a code.`}
                 pad={<DigitGrid tone="hero" order={order} highlight={false} onDelete={() => setCode(c => c.slice(0, -1))}
                                 onDigit={d => {
                                   const next = (code + d).slice(0, 6);
                                   setCode(next);
                                   if (next.length === 6) {
                                     setOrder(shuffledDigits());
                                     setStep('pin');
                                   }
                                 }} />}
                 action={<PadLink label="Send it again" onPress={() => void attempt(async () => {
                 if (guest) {
                   await sendCode(guest.id);
                 }
               })} />}>
        <View style={{marginTop: 26}}><OtpInput value={code} onChange={setCode} tone="hero" /></View>
        {devCode ? (
          <Text variant="callout" color={t.c.onHero} style={{marginTop: 18}} accessibilityLabel="Use sandbox code" onPress={() => {
            setCode(devCode);
            setStep('pin');
          }}>Test mode: tap to use {devCode}</Text>
        ) : null}
        <Problem text={error} />
      </AuthShell>
    );
  }

  return (
    <AuthShell onBack={back} title={`Pay ${formatShort(amount, currency)}`} seed={shop}
               message="Enter your PIN for other phones. Never type your wallet PIN here."
               pad={<PinPad tone="hero" scramble busy={busy} error={error} onComplete={pin => void pay(pin)} />}
               action={<PadLink label="Don't pay" onPress={onCancel} />}>
      <Text variant="headline" color={t.c.onHero} style={{marginTop: 14}}>to {shop}</Text>
    </AuthShell>
  );
}

function Way({icon, title, text, busy, onPress}: {icon: IconName; title: string; text: string; busy: boolean; onPress(): void}):
  React.JSX.Element {
  const t = useTheme();
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={title} disabled={busy} onPress={onPress}
               style={({pressed}) => ({flexDirection: 'row', gap: 16, alignItems: 'center', padding: 18, borderRadius: t.radius.lg,
                 backgroundColor: pressed ? '#23614C' : t.c.heroRaised, opacity: busy ? 0.6 : 1})}>
      <Icon name={icon} size={34} color={t.c.primary} strokeWidth={1.6} />
      <View style={{flex: 1}}>
        <Text variant="subhead" color={t.c.onHero}>{title}</Text>
        <Text variant="callout" color={t.c.onHeroMuted}>{text}</Text>
      </View>
    </Pressable>
  );
}

function Problem({text}: {text: string | null}): React.JSX.Element | null {
  return text ? <Text variant="callout" color="#FFB3A4" style={{marginTop: 16}} testID="guest-error">{text}</Text> : null;
}
