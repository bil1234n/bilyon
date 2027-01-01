/** "Sign in to the website with your phone": match the number on the computer, confirm, done. No password to steal. */
import React, {useEffect, useState} from 'react';
import {View} from 'react-native';
import type {WebLoginInfo} from '../../api/client';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Banner, Button, Card, ListItem, Avatar, Screen, SkeletonList, Text} from '../../ui/components';
import {useTheme} from '../../ui/theme';
import {Pressable} from 'react-native';
import {errorText} from '../errors';

export function WebLoginScreen({navigation, route}: MainScreenProps<'WebLogin'>): React.JSX.Element {
  const t = useTheme();
  const {api} = useApp();
  const confirm = useConfirm();
  const {id} = route.params;
  const [info, setInfo] = useState<WebLoginInfo | null>(null);
  const [state, setState] = useState<'ask' | 'busy' | 'in' | 'refused'>('ask');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.webLogin(id).then(setInfo).catch(e => setError(errorText(e)));
  }, [api, id]);

  async function answer(number: number | null): Promise<void> {
    setState('busy');
    setError(null);
    try {
      if (number === null) {
        await api.answerWebLogin(id, false, null);
        setState('refused');
      } else {
        await api.withStepUp(confirm({title: 'Sign in on the web'}), tok => api.answerWebLogin(id, true, number, tok));
        setState('in');
      }
    } catch (e) {
      setState('ask');
      if ((e as {code?: string}).code !== 'CONFIRM_CANCELLED') {
        setError(errorText(e));
      }
    }
  }

  if (state === 'in' || state === 'refused') {
    return (
      <Screen title="Web sign-in" onBack={() => navigation.goBack()} footer={<Button title="Done" onPress={() => navigation.goBack()} />}>
        <Banner tone={state === 'in' ? 'success' : 'info'} icon={state === 'in' ? 'check' : 'shield'}
                title={state === 'in' ? 'You\'re signed in on the computer' : 'Refused. Nobody was signed in.'}
                message={state === 'in' ? 'You can sign it out any time under Security.'
                  : 'If somebody sent you that code, they were trying to get into your account. You did the right thing.'} />
      </Screen>
    );
  }
  return (
    <Screen title="Web sign-in" onBack={() => navigation.goBack()} footer={info ? (
      <Button title="This isn't me" kind="danger" loading={state === 'busy'} onPress={() => void answer(null)} />
    ) : undefined}>
      {error ? <Banner tone="danger" title={error} /> : null}
      {!info && !error ? <SkeletonList rows={2} /> : null}
      {info ? (
        <>
          <Text variant="title" style={{marginTop: 4}}>Which number is on the computer?</Text>
          <Text tone="muted" style={{marginTop: 8, marginBottom: 20}}>
            Only continue if you opened Bilyon on that computer yourself, just now.
          </Text>
          <View style={{flexDirection: 'row', gap: 12}}>
            {info.numbers.map(n => (
              <Pressable key={n} accessibilityRole="button" accessibilityLabel={`Number ${n}`} disabled={state === 'busy'}
                         onPress={() => void answer(n)} style={({pressed}) => ({flex: 1, height: 96, borderRadius: t.radius.lg,
                           backgroundColor: pressed ? t.c.accentSoft : t.c.surfaceAlt, alignItems: 'center',
                           justifyContent: 'center'})}>
                <Text variant="money">{n}</Text>
              </Pressable>
            ))}
          </View>
          <Card padded={false} style={{paddingHorizontal: 16, marginTop: 24}}>
            <ListItem title={info.browser} subtitle={info.ip ? `From ${info.ip}` : 'Unknown place'} left={<Avatar name="web" icon="globe" />} />
          </Card>
        </>
      ) : null}
    </Screen>
  );
}
