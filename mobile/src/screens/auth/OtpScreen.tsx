import React, {useEffect, useRef, useState} from 'react';
import {Pressable, View} from 'react-native';
import {formatPhone} from '../../auth/deviceStore';
import type {AuthScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Text} from '../../ui/components';
import {OtpInput} from '../../ui/OtpInput';
import {DigitGrid} from '../../ui/PinPad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {AuthShell, PadLink} from './AuthShell';

/** Step 2, only on a phone we haven't seen: the SMS code. Submits itself on the 6th digit. */
export function OtpScreen({navigation, route}: AuthScreenProps<'Otp'>): React.JSX.Element {
  const t = useTheme();
  const {api} = useApp();
  const {purpose} = route.params;
  const [otp, setOtp] = useState(route.params.otp);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [wait, setWait] = useState(otp.resend_after);
  const submitted = useRef('');

  useEffect(() => {
    if (wait <= 0) {
      return;
    }
    const id = setTimeout(() => setWait(w => w - 1), 1000);
    return () => clearTimeout(id);
  }, [wait]);

  useEffect(() => {
    if (code.length === 6 && submitted.current !== code && !busy) {
      submitted.current = code;
      void verify(code);
    }
  });

  function edit(v: string): void {
    setCode(v.replace(/\D/g, '').slice(0, 6));
    setError(null);
  }

  async function verify(c: string): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const v = await api.phoneVerify(otp.otp_id, c);
      if (purpose === 'reset_pin') {
        navigation.replace('CreatePin', {mode: 'reset', ticket: v.ticket, phone: v.phone});
      } else if (v.account_exists && v.user) {
        navigation.replace('PinLogin', {mode: 'enroll', ticket: v.ticket, phone: v.phone, name: v.user.display_name});
      } else {
        navigation.replace('ProfileSetup', {ticket: v.ticket, phone: v.phone});
      }
    } catch (e) {
      setError(errorText(e));
      setCode('');
      submitted.current = '';
    } finally {
      setBusy(false);
    }
  }

  async function resend(): Promise<void> {
    setError(null);
    try {
      const next = await api.phoneStart(otp.phone, purpose);
      setOtp(next);
      setWait(next.resend_after);
      setCode('');
    } catch (e) {
      setError(errorText(e));
    }
  }

  return (
    <AuthShell onBack={() => navigation.goBack()} title="Enter the code"
               message={otp.test_code ? 'This is a test system, so no SMS was sent. Type the test code you were given.'
                 : `Sent by SMS to ${formatPhone(otp.phone)}. It works for ${Math.round(otp.expires_in / 60)} minutes.`}
               pad={<DigitGrid tone="hero" onDigit={d => !busy && edit(code + d)} onDelete={() => edit(code.slice(0, -1))} />}
               action={wait > 0
                 ? <PadLink label={`Send a new code in 0:${String(wait).padStart(2, '0')}`} />
                 : <PadLink label="Send a new code" muted={false} onPress={resend} />}>
      <View style={{marginTop: 26}}>
        <OtpInput value={code} onChange={edit} error={!!error} tone="hero" />
      </View>
      <View style={{minHeight: 52, marginTop: 14, justifyContent: 'center'}}>
        {error ? <Text variant="callout" color="#FFB3A4">{error}</Text>
          : busy ? <Text variant="callout" color={t.c.onHeroMuted}>Checking…</Text> : null}
      </View>
      {otp.dev_code ? (
        <Pressable onPress={() => setCode(otp.dev_code ?? '')} accessibilityLabel="Use sandbox code" hitSlop={8}
>
          <Text variant="callout" color={t.c.onHero}>Test mode: tap to use {otp.dev_code}</Text>
        </Pressable>
      ) : null}
    </AuthShell>
  );
}
