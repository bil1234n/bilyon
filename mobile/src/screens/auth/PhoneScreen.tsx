import React, {useState} from 'react';
import {TextInput, View} from 'react-native';
import {groupNational, nationalDigits} from '../../auth/deviceStore';
import type {AuthScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Button, inputReset, Text} from '../../ui/components';
import {DigitGrid} from '../../ui/PinPad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {AuthShell, PadLink} from './AuthShell';

/**
 * Step 1: your phone number, nothing else. A number this phone already knows goes straight to its PIN; a new one is
 * checked by SMS first. The field is a real text input (so paste, autofill and screen readers work), but the digits
 * come from our own keypad: the system keyboard never slides over the page.
 */
export function PhoneScreen({navigation}: AuthScreenProps<'Phone'>): React.JSX.Element {
  const t = useTheme();
  const {api, knownDevice} = useApp();
  const [digits, setDigits] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const valid = /^[79]\d{8}$/.test(digits);
  const wrongStart = digits.length > 0 && !/^[79]/.test(digits);

  function edit(v: string): void {
    setDigits(nationalDigits(v));
    setError(null);
  }

  async function next(): Promise<void> {
    if (!valid || busy) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const phone = `+251${digits}`;
      if (await knownDevice(phone)) {
        navigation.replace('PinLogin', {mode: 'login'});
        return;
      }
      navigation.navigate('Otp', {otp: await api.phoneStart(phone), purpose: 'sign_in'});
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell title="Your phone number" message="Sign in or open a wallet with your mobile number." pad={(
      <DigitGrid tone="hero" deleteLabel="Delete number" onDigit={d => edit((digits + d).replace(/^0/, ''))}
                 onDelete={() => edit(digits.slice(0, -1))} />
    )} action={(
      <>
        <Button title="Continue" onPress={next} loading={busy} disabled={!valid} testID="phone-continue" tone="hero" />
        <PadLink label="Use a passkey instead" onPress={() => navigation.navigate('Auth', {mode: 'signin'})} />
      </>
    )}>
      <View style={{flexDirection: 'row', alignItems: 'center', marginTop: 28, paddingBottom: 12,
        borderBottomWidth: 2, borderBottomColor: error || wrongStart ? '#FF9484' : valid ? t.c.primary : '#3B6B59'}}>
        <Text variant="money" color={t.c.onHeroMuted} style={{fontSize: 27, lineHeight: 36, letterSpacing: -0.6}}>+251</Text>
        <TextInput value={groupNational(digits)} onChangeText={edit} placeholder="91 234 5678"
                   placeholderTextColor="#5C8A78" keyboardType="phone-pad" autoFocus showSoftInputOnFocus={false}
                   inputMode="none" textContentType="telephoneNumber" autoComplete="tel"
                   accessibilityLabel="Phone number" maxLength={13} onSubmitEditing={next}
                   selectionColor={t.c.primary} cursorColor={t.c.primary}
                   style={[t.type.money, inputReset, {flex: 1, minWidth: 0, marginLeft: 12, padding: 0, fontSize: 27,
                     lineHeight: 36, height: 40, letterSpacing: -0.4, color: t.c.onHero}]} />
      </View>
      <View style={{minHeight: 24, marginTop: 10}}>
        {error ? <Text variant="callout" color="#FFB3A4" testID="phone-error">{error}</Text>
          : wrongStart ? <Text variant="callout" color="#FFB3A4">Ethiopian mobile numbers start with 9 or 7.</Text>
            : null}
      </View>
    </AuthShell>
  );
}
