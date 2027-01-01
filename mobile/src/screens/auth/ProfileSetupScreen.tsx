import React, {useState} from 'react';
import {View} from 'react-native';
import type {AuthScreenProps} from '../../navigation/types';
import {Button, Chip, Row, Screen, Text, TextField} from '../../ui/components';

const HANDLE = /^[a-z0-9_]{3,32}$/;

function suggestions(name: string, phone: string): string[] {
  const base = name.toLowerCase().normalize('NFKD').replace(/[^a-z0-9 ]/g, '').trim().split(/\s+/).filter(Boolean);
  const tail = phone.slice(-3);
  const out = [base.join('_'), base[0] ?? '', base.length > 1 ? `${base[0]}${base[1]?.[0] ?? ''}` : '',
    `${base[0] ?? 'user'}${tail}`].filter(h => HANDLE.test(h));
  return [...new Set(out)].slice(0, 3);
}

/** Step 3 for a new number: what should people call you? */
export function ProfileSetupScreen({navigation, route}: AuthScreenProps<'ProfileSetup'>): React.JSX.Element {
  const {ticket, phone} = route.params;
  const [name, setName] = useState('');
  const [handle, setHandle] = useState('');
  const handleOk = HANDLE.test(handle);
  const sugg = suggestions(name, phone);

  return (
    <Screen onBack={() => navigation.goBack()} title="" footer={(
      <Button title="Continue" disabled={!name.trim() || !handleOk}
              onPress={() => navigation.navigate('CreatePin', {mode: 'register', ticket, phone, handle,
                displayName: name.trim()})} />
    )}>
      <Text variant="display" style={{marginTop: 4}}>Set up your profile</Text>
      <Text tone="muted" style={{marginTop: 8, marginBottom: 28}}>
        People see this name when you pay them. Use your real one so they know it's you.
      </Text>
      <TextField label="Full name" value={name} onChangeText={setName} placeholder="Abebe Kebede" autoFocus
                 autoCapitalize="words" autoComplete="name" maxLength={80} accessibilityLabel="Full name" />
      <TextField label="Handle" value={handle} placeholder="abebe" icon="user" autoCapitalize="none"
                 autoCorrect={false} maxLength={32} accessibilityLabel="Handle"
                 onChangeText={v => setHandle(v.replace(/^@/, '').toLowerCase())}
                 error={handle && !handleOk ? '3 to 32 letters, numbers or _' : null} />
      {sugg.length && !handleOk ? (
        <View>
          <Text variant="caption" tone="muted" style={{marginBottom: 8}}>Free to use</Text>
          <Row gap={8} wrap>
            {sugg.map(s => <Chip key={s} label={`@${s}`} onPress={() => setHandle(s)} />)}
          </Row>
        </View>
      ) : null}
    </Screen>
  );
}
