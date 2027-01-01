import React, {useState} from 'react';
import type {MainScreenProps} from '../navigation/types';
import {useApp} from '../state/AppContext';
import {Banner, Button, Card, Screen, Section, Segmented, Text, TextField} from '../ui/components';

/** What the browser version pretends to have, and which server it talks to. Not reachable on a real phone. */
export function SimulatorScreen({navigation}: MainScreenProps<'Simulator'>): React.JSX.Element {
  const {simulator, setApiBaseUrl, api} = useApp();
  const {tee} = simulator;
  const [match, setMatch] = useState(tee.biometricMatch);
  const [url, setUrl] = useState(api.baseUrl);
  const [saved, setSaved] = useState(false);
  return (
    <Screen title="Demo phone" subtitle="A browser has no fingerprint sensor or security chip" onBack={() => navigation.goBack()}>
      <Section title="Fingerprint" style={{marginTop: 8}}>
        <Segmented value={match ? 'yes' : 'no'} onChange={v => {
          tee.biometricMatch = v === 'yes';
          setMatch(v === 'yes');
        }} options={[{value: 'yes', label: 'Recognised'}, {value: 'no', label: 'Not recognised'}]} />
        <Text variant="caption" tone="muted" style={{marginTop: 10}}>
          What the pretend sensor answers the next time the app asks for a finger.
        </Text>
      </Section>
      <Section title="Server">
        <Card>
          <TextField label="Address" value={url} onChangeText={v => {
            setUrl(v);
            setSaved(false);
          }} />
          <Button title="Use this server" kind="secondary" disabled={!/^https?:\/\/.+/.test(url)} onPress={() => {
            setApiBaseUrl(url);
            setSaved(true);
          }} />
        </Card>
        {saved ? <Banner tone="success" title="Now talking to this server" /> : null}
      </Section>
    </Screen>
  );
}
