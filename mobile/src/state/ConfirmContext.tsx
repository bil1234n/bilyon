/**
 * Confirming a payment. Every payment that needs it slides up one sheet that says who and how much; you approve with
 * fingerprint or face, or with your PIN. Large amounts ask for both. What you approve is bound to that exact payment:
 * the server hashes it, the phone's chip signs the hash, and the approval works once.
 *
 *   const confirm = useConfirm();
 *   await api.withStepUp(confirm({title: 'Pay Abebe', amount, currency}), tok => api.transfer(..., tok));
 */
import React, {createContext, useCallback, useContext, useEffect, useRef, useState} from 'react';
import {Modal, Pressable, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {ApiError, StepUpAsk, StepUpAuthorizer} from '../api/client';
import {biometricName} from '../lib/biometrics';
import {formatMinor} from '../lib/money';
import {pinError} from '../screens/auth/Unlock';
import {Avatar, Button, Text} from '../ui/components';
import {Icon} from '../ui/Icon';
import {PinPad} from '../ui/PinPad';
import {useTheme} from '../ui/theme';
import {useApp} from './AppContext';

export interface ConfirmSummary {
  title?: string;
  subtitle?: string;
  amount?: number;
  currency?: string;
  avatar?: string;
}

export class ConfirmCancelled extends Error {
  code = 'CONFIRM_CANCELLED';

  constructor() {
    super('Payment cancelled');
  }
}

type Pending = {intent: Record<string, unknown>; methods: string[]; ask: StepUpAsk; summary: ConfirmSummary;
  resolve(token: string): void; reject(e: unknown): void};

const Ctx = createContext<((s?: ConfirmSummary) => StepUpAuthorizer) | null>(null);

export function ConfirmProvider({children}: {children: React.ReactNode}): React.JSX.Element {
  const {api, hardware, me} = useApp();
  const [pending, setPending] = useState<Pending | null>(null);
  const meRef = useRef(me);
  meRef.current = me;

  const confirm = useCallback((summary: ConfirmSummary = {}): StepUpAuthorizer => (intent, methods, ask) => {
    const hasPin = meRef.current?.user.has_pin ?? methods.includes('pin');
    if (!hasPin || !(methods.includes('pin') || methods.includes('bio'))) {
      return api.stepUp(intent, hardware.passkeys); // passkey-only accounts: straight to the system prompt
    }
    const amount = summary.amount ?? (typeof intent.amount === 'number' ? intent.amount : undefined);
    const currency = summary.currency ?? (typeof intent.currency === 'string' ? intent.currency : undefined);
    return new Promise<string>((resolve, reject) => setPending({intent, methods, ask: ask ?? {need: 'any', hash: ''},
      summary: {...summary, amount, currency}, resolve, reject}));
  }, [api, hardware]);

  return (
    <Ctx.Provider value={confirm}>
      {children}
      {pending ? <ConfirmSheet pending={pending} onDone={() => setPending(null)} /> : null}
    </Ctx.Provider>
  );
}

function ConfirmSheet({pending, onDone}: {pending: Pending; onDone(): void}): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  const {api, hardware, pinDevice, signals, actAs} = useApp();
  const {summary, intent, ask, methods} = pending;
  const bio = biometricName(signals);
  const canBio = methods.includes('bio') && !!pinDevice?.biometrics && !!ask.hash;
  const both = ask.need === 'all';
  const [step, setStep] = useState<'bio' | 'pin'>(canBio ? 'bio' : 'pin');
  const [prior, setPrior] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  const finish = (settle: () => void) => {
    settle();
    onDone();
  };
  const cancel = () => finish(() => pending.reject(new ConfirmCancelled()));

  const reason = summary.amount !== undefined && summary.currency
    ? `${summary.title ?? 'Pay'} ${formatMinor(summary.amount, summary.currency)}` : summary.title ?? 'Confirm';

  const withBio = async (): Promise<void> => {
    if (!pinDevice) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const token = await api.bioStepUp(actAs(pinDevice.phone), intent, ask.hash, reason);
      if (both) {
        setPrior(token);
        setStep('pin');
        setBusy(false);
      } else {
        finish(() => pending.resolve(token));
      }
    } catch (e) {
      setBusy(false);
      const code = (e as {code?: string}).code;
      if (code === 'USER_VERIFICATION_FAILED') {
        setError(`That ${bio.word} wasn't recognised.`);
      } else if (['PIN_NEEDED', 'BIO_INVALID', 'BIO_NOT_ENABLED', 'NO_BIOMETRICS'].includes(code ?? '')) {
        setStep('pin');
        setError(code === 'PIN_NEEDED' ? 'Enter your PIN this time. We ask for it once a week.' : null);
      } else {
        finish(() => pending.reject(e));
      }
    }
  };

  // The sheet and the system prompt appear together: one look, one touch.
  useEffect(() => {
    if (canBio && !started.current) {
      started.current = true;
      void withBio();
    }
  });

  const withPin = async (pin: string): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      const token = await api.pinStepUp(intent, pin, prior);
      finish(() => pending.resolve(token));
    } catch (e) {
      setBusy(false);
      if (e instanceof ApiError && e.code === 'PIN_INVALID') {
        setError(pinError(e));
      } else {
        finish(() => pending.reject(e));
      }
    }
  };

  const passkey = !canBio && methods.includes('passkey') ? async () => {
    try {
      const token = await api.stepUp(intent, hardware.passkeys);
      finish(() => pending.resolve(token));
    } catch {
      setError('That didn\'t work. Use your PIN.');
    }
  } : undefined;

  return (
    <Modal visible transparent animationType="slide" onRequestClose={cancel}>
      <Pressable accessibilityLabel="Cancel payment" style={{flex: 1, backgroundColor: t.c.overlay}} onPress={cancel} />
      <View testID="pin-sheet" style={{backgroundColor: t.c.elevated, borderTopLeftRadius: t.radius.sheet,
        borderTopRightRadius: t.radius.sheet, paddingHorizontal: 22, paddingTop: 10, paddingBottom: insets.bottom + 14}}>
        <View style={{alignSelf: 'center', width: 36, height: 4, borderRadius: 2, backgroundColor: t.c.border}} />
        <View style={{flexDirection: 'row', alignItems: 'center', marginTop: 14}}>
          <Text variant="headline" style={{flex: 1}}>
            {step === 'bio' ? `Confirm with your ${bio.word}` : prior ? 'Now enter your PIN' : 'Enter your PIN'}
          </Text>
          <Pressable onPress={cancel} accessibilityLabel="Close" hitSlop={12}>
            <Icon name="close" color={t.c.textMuted} />
          </Pressable>
        </View>
        {summary.amount !== undefined && summary.currency ? (
          <View style={{alignItems: 'center', marginTop: 14, marginBottom: 6, gap: 6}}>
            {summary.avatar ? <Avatar name={summary.avatar} size={44} /> : null}
            {summary.title ? <Text variant="callout" tone="muted">{summary.title}</Text> : null}
            <Text variant="money" style={{fontSize: 34, lineHeight: 41}} testID="confirm-amount">
              {formatMinor(summary.amount, summary.currency)}
            </Text>
            {summary.subtitle ? <Text variant="caption" tone="muted">{summary.subtitle}</Text> : null}
          </View>
        ) : (
          <Text variant="callout" tone="muted" style={{marginTop: 8, marginBottom: 10}}>
            {summary.title ?? 'Confirm this payment'}
          </Text>
        )}
        {both ? (
          <Text variant="caption" tone="muted" center style={{marginTop: 4}}>
            Large amounts need your {bio.word} and your PIN.
          </Text>
        ) : null}
        {step === 'bio' ? (
          <View style={{alignItems: 'center', paddingVertical: 26, gap: 22}}>
            <Pressable accessibilityRole="button" accessibilityLabel={`Use ${bio.word}`} disabled={busy}
                       onPress={() => void withBio()} style={({pressed}) => ({width: 96, height: 96, borderRadius: 48,
                         backgroundColor: pressed ? t.c.primaryPressed : t.c.primary, alignItems: 'center',
                         justifyContent: 'center'})}>
              <Icon name={bio.icon} size={50} color={t.c.onPrimary} strokeWidth={1.7} />
            </Pressable>
            <Text variant="callout" tone={error ? 'danger' : 'muted'} center style={{minHeight: 20}}>{error ?? ' '}</Text>
            {both ? null : (
              <Button title="Use PIN instead" kind="secondary" size="md" onPress={() => {
                setError(null);
                setStep('pin');
              }} />
            )}
          </View>
        ) : (
          <View style={{marginTop: 10}}>
            <PinPad onComplete={withPin} busy={busy} error={error} compact biometricIcon={bio.icon}
                    onBiometric={canBio && !both ? () => setStep('bio') : passkey} />
          </View>
        )}
        <View style={{flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6, marginTop: 4}}>
          <Icon name="lock" size={14} color={t.c.textFaint} />
          <Text variant="caption" tone="faint">Bilyon will never ask for your PIN by call or SMS</Text>
        </View>
      </View>
    </Modal>
  );
}

export function useConfirm(): (s?: ConfirmSummary) => StepUpAuthorizer {
  const v = useContext(Ctx);
  if (!v) {
    throw new Error('useConfirm outside ConfirmProvider');
  }
  return v;
}
