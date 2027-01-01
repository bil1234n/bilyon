import React, {useState} from 'react';
import {View} from 'react-native';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Screen, Text} from '../../ui/components';
import {PinPad} from '../../ui/PinPad';
import {useToast} from '../../ui/Toast';
import {weakPinReason} from '../auth/CreatePinScreen';
import {errorText} from '../errors';

/** Current PIN -> new PIN -> confirm. */
export function ChangePinScreen({navigation}: MainScreenProps<'ChangePin'>): React.JSX.Element {
  const {api, me} = useApp();
  const toast = useToast();
  const [oldPin, setOldPin] = useState<string | null>(null);
  const [newPin, setNewPin] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const step = oldPin === null ? 0 : newPin === null ? 1 : 2;

  async function done(pin: string): Promise<void> {
    setError(null);
    if (step === 0) {
      setOldPin(pin);
      return;
    }
    if (step === 1) {
      const weak = weakPinReason(pin, me?.user.phone ?? '');
      if (weak || pin === oldPin) {
        setError(weak ?? 'Choose a different PIN.');
        return;
      }
      setNewPin(pin);
      return;
    }
    if (pin !== newPin) {
      setNewPin(null);
      setError('PINs didn\'t match. Enter the new PIN again.');
      return;
    }
    setBusy(true);
    try {
      await api.changePin(oldPin ?? '', pin);
      toast({tone: 'success', title: 'PIN changed'});
      navigation.goBack();
    } catch (e) {
      setBusy(false);
      setOldPin(null);
      setNewPin(null);
      setError(errorText(e));
    }
  }

  const title = ['Enter your current PIN', 'Choose a new PIN', 'Confirm your new PIN'][step];
  return (
    <Screen title="Change PIN" onBack={() => navigation.goBack()} scroll={false}>
      <View style={{flex: 1, justifyContent: 'space-between'}}>
        <Text variant="headline" center style={{marginTop: 30}}>{title}</Text>
        <PinPad key={step} onComplete={done} busy={busy} error={error} />
      </View>
    </Screen>
  );
}
