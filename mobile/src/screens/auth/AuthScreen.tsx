import React, {useState} from 'react';
import {View} from 'react-native';
import type {AuthScreenProps} from '../../navigation/types';
import {PASSKEY_ACCOUNT, useApp} from '../../state/AppContext';
import {Banner, Button, Screen, Text, TextField} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';

/** Passkey sign-up / sign-in. The session is tied to this phone's own key, like every other sign-in. */
export function AuthScreen({navigation, route}: AuthScreenProps<'Auth'>): React.JSX.Element {
  const t = useTheme();
  const {api, hardware, setSession, enrolment} = useApp();
  const signup = route.params.mode === 'signup';
  const [handle, setHandle] = useState('');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      setStep(signup ? 'Creating your passkey…' : 'Confirm with your passkey…');
      const bind = (ticket: string) => enrolment(PASSKEY_ACCOUNT, ticket);
      const s = signup ? await api.register(handle, name || handle, hardware.passkeys, bind)
        : await api.login(handle || null, hardware.passkeys, bind);
      await setSession(s, PASSKEY_ACCOUNT);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
      setStep(null);
    }
  }

  const handleError = handle && !/^@?[a-zA-Z0-9_]{3,32}$/.test(handle) ? '3–32 letters, numbers or _' : null;
  return (
    <Screen onBack={() => navigation.goBack()} footer={(
      <Button title={signup ? 'Create account with passkey' : 'Sign in with passkey'} icon="key" loading={busy}
              disabled={signup ? !handle || !!handleError : !!handleError} onPress={submit} />
    )}>
      <View style={{width: 64, height: 64, borderRadius: 20, backgroundColor: t.c.primarySoft, alignItems: 'center',
        justifyContent: 'center', marginTop: 8}}>
        <Icon name="key" size={30} color={t.c.primary} />
      </View>
      <Text variant="title" style={{marginTop: 18}}>{signup ? 'Create your Bilyon' : 'Welcome back'}</Text>
      <Text variant="body" tone="muted" style={{marginTop: 6, marginBottom: 24}}>
        {signup ? 'Pick a handle people can pay. Your passkey stays in this phone\'s secure hardware.'
          : 'Use the passkey saved on this phone. Leave the handle empty to choose from your saved passkeys.'}
      </Text>
      <TextField label="Handle" placeholder="@yourname" icon="user" value={handle} onChangeText={setHandle}
                 error={handleError} />
      {signup ? <TextField label="Your name" placeholder="How friends see you" value={name} onChangeText={setName}
                           autoCapitalize="words" /> : null}
      {hardware.mode === 'simulator' ? (
        <Banner tone="info" icon="cpu" title="Simulator mode"
                message="No secure hardware detected, so passkeys and keys use the built-in TEE simulator." />
      ) : null}
      {step ? <Text variant="callout" tone="muted" center style={{marginTop: 12}}>{step}</Text> : null}
      {error ? <Banner tone="danger" title="Couldn't continue" message={error} /> : null}
    </Screen>
  );
}
