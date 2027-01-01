/**
 * Touch to pay. One screen for both sides of a payment, on the green cloth. Works the same with and without internet:
 * money that was loaded onto the phone is signed over to the other phone directly, over NFC or Bluetooth.
 */
import {useIsFocused} from '@react-navigation/native';
import React, {useEffect, useState} from 'react';
import {ActivityIndicator, StatusBar, useWindowDimensions, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import type {MainStackParams} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import type {RadioAvailability} from '../../touch/radio';
import {Button, Chip, IconButton, Row, Segmented, Sheet, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {useTheme} from '../../ui/theme';
import {CollectPane, CollectPreset, SPEAK_KEY, SpeakPreference} from './CollectPane';
import {PayPane} from './PayPane';
import {useOfflineWallet} from './useWallet';

type Mode = 'pay' | 'collect';

export function TouchScreen({navigation, route}: {
  navigation: {navigate(name: never, params?: never): void; goBack(): void; canGoBack(): boolean;
    setOptions(o: object): void};
  route: {name: string; params?: MainStackParams['Touch']};
}): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  const {height} = useWindowDimensions();
  const {hardware, kv, signals} = useApp();
  const tampered = !!signals && (signals.rooted || signals.hooked);
  const {wallet, error, retry, bump} = useOfflineWallet();
  const inStack = route.name === 'Touch';
  const [mode, setMode] = useState<Mode>(route.params?.collect ? 'collect' : 'pay');
  const [offer, setOffer] = useState(route.params?.offer);
  const [radio, setRadio] = useState<RadioAvailability | null>(null);
  const [settings, setSettings] = useState(false);
  const [yellow, setYellow] = useState(false);
  const [above, setAbove] = useState(60);
  const focused = useIsFocused();

  useEffect(() => {
    if (route.params?.offer) {
      setMode('pay');
      setOffer(route.params.offer);
    }
  }, [route.params]);
  useEffect(() => {
    if (focused) {
      hardware.radio?.availability().then(setRadio).catch(() => setRadio(null));
    }
  }, [focused, hardware]);

  // The tab bar joins in: nothing on the phone stays green once the money has arrived.
  useEffect(() => {
    navigation.setOptions({tabBarStyle: {backgroundColor: yellow && focused ? t.c.primary : undefined}});
  }, [navigation, yellow, focused, t]);
  useEffect(() => {
    if (!focused || mode === 'pay') {
      setYellow(false);
    }
  }, [focused, mode]);

  const done = (): void => {
    setYellow(false);
    setOffer(undefined);
    if (inStack && navigation.canGoBack()) {
      navigation.goBack();
    }
  };
  const coin = Math.min(208, Math.max(132, height * 0.235));
  const foot = inStack ? insets.bottom + 18 : 30;
  const preset: CollectPreset | undefined = route.params?.collect;
  const off = radio?.problem === 'nfc_off' ? 'NFC is off. Turn it on in your phone\'s settings for the quickest touch.'
    : radio?.problem === 'bluetooth_off' ? 'Bluetooth is off. Turn it on to pay by touch.'
      : radio?.problem === 'permission' ? 'Allow Bluetooth for Bilyon in settings to pay by touch.' : null;

  return (
    <View style={{flex: 1, backgroundColor: t.c.hero}}>
      {focused ? <StatusBar barStyle="light-content" backgroundColor={t.c.hero} /> : null}
      <View onLayout={e => setAbove(e.nativeEvent.layout.height)}
            style={{paddingTop: insets.top + 8, paddingHorizontal: 20, paddingBottom: 8, flexDirection: 'row',
              alignItems: 'center', gap: 10}}>
        {inStack ? <IconButton icon="chevronLeft" label="Back" tone="hero" onPress={done} /> : null}
        <View style={{flex: 1}}>
          {preset?.amount || offer ? <Text variant="headline" color={t.c.onHero}>{offer ? 'Pay without internet' : 'Get paid by touch'}</Text> : (
            <Segmented<Mode> tone="hero" value={mode} onChange={setMode}
                             options={[{value: 'pay', label: 'Pay'}, {value: 'collect', label: 'Get paid'}]} />
          )}
        </View>
        {mode === 'collect' ? <IconButton icon="sound" label="Spoken payments" tone="hero" onPress={() => setSettings(true)} /> : null}
      </View>
      {off && !offer ? (
        <Text variant="callout" color="#FFD9A0" style={{paddingHorizontal: 24, paddingTop: 12}}>{off}</Text>
      ) : null}
      {tampered ? (
        <View style={{flex: 1, justifyContent: 'center', padding: 28, gap: 14}} testID="touch-tampered">
          <Icon name="alert" size={40} color={t.c.primary} />
          <Text variant="title" color={t.c.onHero}>Offline money is off on this phone</Text>
          <Text color={t.c.onHeroMuted}>
            {signals.rooted ? 'This phone has been rooted, so other apps could reach money that is kept on it.'
              : 'Another app on this phone can see or change what Bilyon does.'} Everything that goes through the internet still works.
          </Text>
        </View>
      ) : wallet && focused ? (
        mode === 'pay'
          ? <PayPane key={offer ?? 'touch'} wallet={wallet} coin={coin} foot={foot} offerCode={offer} bump={bump} onDone={done}
                     onScan={() => navigation.navigate('Scan' as never)} />
          : <CollectPane wallet={wallet} coin={coin} foot={foot} preset={preset} onDone={done} bump={bump} above={above}
                         onYellow={setYellow} />
      ) : (
        <View style={{flex: 1, alignItems: 'center', justifyContent: 'center', padding: 28, gap: 14}}>
          {error ? (
            <>
              <Text variant="headline" color={t.c.onHero} center>Connect once to get ready</Text>
              <Text color={t.c.onHeroMuted} center>{error}</Text>
              <Button title="Try again" tone="hero" size="md" onPress={retry} />
            </>
          ) : <ActivityIndicator color={t.c.primary} />}
        </View>
      )}
      <SpeakSheet visible={settings} onClose={() => setSettings(false)} kv={kv} canSpeak={!!hardware.voice} />
    </View>
  );
}

function SpeakSheet({visible, onClose, kv, canSpeak}: {visible: boolean; onClose(): void;
  kv: ReturnType<typeof useApp>['kv']; canSpeak: boolean}): React.JSX.Element {
  const [value, setValue] = useState<SpeakPreference>('en');
  useEffect(() => {
    void kv.getItem(SPEAK_KEY).then(v => setValue((v as SpeakPreference | null) ?? 'en'));
  }, [kv, visible]);
  const pick = (v: SpeakPreference): void => {
    setValue(v);
    void kv.setItem(SPEAK_KEY, v);
  };
  return (
    <Sheet visible={visible} onClose={onClose} title="Say payments out loud">
      <Text tone="muted" style={{marginBottom: 16}}>
        {canSpeak ? 'When a payment has really arrived, your phone says the amount. A fake screenshot stays silent.'
          : 'This phone has no speech engine installed.'}
      </Text>
      <Row gap={8} wrap>
        <Chip label="Off" active={value === 'off'} onPress={() => pick('off')} />
        <Chip label="English" active={value === 'en'} onPress={() => pick('en')} />
        <Chip label="አማርኛ" active={value === 'am'} onPress={() => pick('am')} />
      </Row>
      <Button title="Done" kind="secondary" style={{marginTop: 20}} onPress={onClose} />
    </Sheet>
  );
}
