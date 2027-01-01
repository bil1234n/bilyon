import React, {useRef, useState} from 'react';
import {View} from 'react-native';
import {ApiError} from '../../api/client';
import {firstName} from '../../lib/format';
import type {AuthScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Avatar} from '../../ui/components';
import {PinPad, PinPadHandle} from '../../ui/PinPad';
import {errorText} from '../errors';
import {AuthShell, PadLink} from './AuthShell';
import {pinError, Unlock} from './Unlock';

/** A trusted phone goes straight to its PIN; after SMS verification on a new phone, the PIN proves it's really you. */
export function PinLoginScreen({navigation, route}: AuthScreenProps<'PinLogin'>): React.JSX.Element | null {
  const {api, pinDevice, enrolment, signInWithPhone} = useApp();
  const params = route.params ?? {mode: 'login' as const};
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pad = useRef<PinPadHandle>(null);

  async function forgot(phone: string): Promise<void> {
    try {
      navigation.navigate('Otp', {otp: await api.phoneStart(phone, 'reset_pin'), purpose: 'reset_pin'});
    } catch (e) {
      setError(errorText(e));
    }
  }

  if (params.mode === 'login') {
    return (
      <Unlock onSwitch={() => navigation.replace('Phone')} onForgotten={() => navigation.replace('Phone')}
              onForgot={() => void forgot(pinDevice?.phone ?? '')} />
    );
  }

  const {ticket, phone, name} = params;
  async function submit(pin: string): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const s = await api.phoneEnroll({ticket, pin, ...(await enrolment(phone, ticket))});
      await signInWithPhone(s, phone, pin);
    } catch (e) {
      setBusy(false);
      if (e instanceof ApiError && e.code === 'TICKET_INVALID') {
        navigation.replace('Phone'); // took too long: the SMS check has to be done again
        return;
      }
      setError(pinError(e));
    }
  }

  return (
    <AuthShell seed={phone} onBack={() => navigation.goBack()}
               above={<View style={{marginBottom: 14}}><Avatar name={name || '?'} size={60} /></View>}
               title="Confirm it's you" titleTestID="welcome-name"
               message={`Enter the PIN for ${firstName(name)}'s wallet to use it on this phone.`}
               pad={<PinPad ref={pad} tone="hero" onComplete={submit} busy={busy} error={error} />}
               action={<PadLink label="Forgot PIN?" onPress={() => void forgot(phone)} />} />
  );
}
