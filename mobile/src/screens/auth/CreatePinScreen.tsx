import React, {useRef, useState} from 'react';
import type {AuthScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Text} from '../../ui/components';
import {PinPad, PinPadHandle} from '../../ui/PinPad';
import {errorText} from '../errors';
import {AuthShell} from './AuthShell';

/** Mirrors the server's rules for instant feedback (the server is still the authority). */
export function weakPinReason(pin: string, phone: string): string | null {
  const d = pin.split('').map(Number);
  const steps = new Set(d.slice(1).map((x, i) => x - (d[i] as number)));
  if (new Set(pin).size === 1) {
    return 'Don\'t repeat the same digit.';
  }
  if (steps.size === 1 && (steps.has(1) || steps.has(-1))) {
    return 'Avoid sequences like 123456.';
  }
  if (phone.endsWith(pin)) {
    return 'Don\'t use the end of your phone number.';
  }
  if (['123123', '121212', '112233', '159753', '147258', '102030'].includes(pin)) {
    return 'That PIN is too common.';
  }
  return null;
}

/** Create (or reset) the 6-digit PIN: enter, then confirm. */
export function CreatePinScreen({navigation, route}: AuthScreenProps<'CreatePin'>): React.JSX.Element {
  const {api, enrolment, signInWithPhone} = useApp();
  const p = route.params;
  const [first, setFirst] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pad = useRef<PinPadHandle>(null);

  async function done(pin: string): Promise<void> {
    if (first === null) {
      const weak = weakPinReason(pin, p.phone);
      if (weak) {
        setError(weak);
        return;
      }
      setError(null);
      setFirst(pin);
      pad.current?.clear();
      return;
    }
    if (pin !== first) {
      setFirst(null);
      setError('PINs didn\'t match. Start again.');
      return;
    }
    setBusy(true);
    try {
      const device = await enrolment(p.phone, p.ticket);
      const s = p.mode === 'reset'
        ? await api.pinReset({ticket: p.ticket, new_pin: pin, ...device})
        : await api.phoneRegister({ticket: p.ticket, handle: p.handle ?? '', display_name: p.displayName ?? '', pin,
          ...device});
      await signInWithPhone(s, p.phone, pin);
    } catch (e) {
      setBusy(false);
      setFirst(null);
      setError(errorText(e));
    }
  }

  const confirming = first !== null;
  return (
    <AuthShell onBack={() => (confirming ? (setFirst(null), pad.current?.clear()) : navigation.goBack())}
               title={confirming ? 'Confirm your PIN' : p.mode === 'reset' ? 'Choose a new PIN' : 'Create your PIN'}
               message={confirming ? 'Enter the same 6 digits again.'
                 : 'You\'ll use these 6 digits to sign in and to approve payments. Never share them, not even with Bilyon.'}
               pad={<PinPad ref={pad} key={confirming ? 'confirm' : 'create'} tone="hero" onComplete={done} busy={busy}
                            error={error} />}>
      {p.mode === 'reset' && !confirming ? (
        <Text variant="callout" color="#FFD9A0" style={{marginTop: 14}}>
          For your safety, large payments stay paused for 24 hours after a PIN reset.
        </Text>
      ) : null}
    </AuthShell>
  );
}
