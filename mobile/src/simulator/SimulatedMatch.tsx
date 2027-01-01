/**
 * Stands in for the phone's own fingerprint / face prompt in the browser version, where there is no sensor. On a real
 * phone the operating system draws this and the app never sees the finger, only a signature from the security chip.
 */
import React, {useEffect, useRef, useState} from 'react';
import {Animated, Modal, Pressable, View} from 'react-native';
import {biometricName} from '../lib/biometrics';
import {useApp} from '../state/AppContext';
import {Text} from '../ui/components';
import {Icon} from '../ui/Icon';
import {useTheme} from '../ui/theme';
import {UserVerificationError} from '../lib/webauthn';

export function SimulatedMatch(): React.JSX.Element | null {
  const t = useTheme();
  const {simulator, hardware, signals} = useApp();
  const [ask, setAsk] = useState<{reason: string; ok(): void; no(): void} | null>(null);
  const [matched, setMatched] = useState(false);
  const pulse = useRef(new Animated.Value(0)).current;
  const bio = biometricName(signals);

  useEffect(() => {
    if (hardware.secureKeys !== simulator.tee) {
      return;
    }
    simulator.tee.onPrompt = reason => new Promise((resolve, reject) => {
      setMatched(false);
      setAsk({reason, ok: resolve, no: () => reject(new UserVerificationError('Cancelled'))});
    });
    return () => {
      simulator.tee.onPrompt = null;
    };
  }, [hardware, simulator]);

  if (!ask) {
    return null;
  }
  const close = (settle: () => void): void => {
    setAsk(null);
    settle();
  };
  const touch = (): void => {
    if (matched) {
      return;
    }
    setMatched(true);
    pulse.setValue(0);
    Animated.timing(pulse, {toValue: 1, duration: 320, useNativeDriver: true}).start(() => close(ask.ok));
  };
  return (
    <Modal visible transparent animationType="fade" onRequestClose={() => close(ask.no)}>
      <Pressable accessibilityLabel="Cancel" style={{flex: 1, backgroundColor: t.c.overlay}} onPress={() => close(ask.no)} />
      <View testID="simulated-match" style={{backgroundColor: t.c.elevated, borderTopLeftRadius: t.radius.sheet,
        borderTopRightRadius: t.radius.sheet, paddingHorizontal: 24, paddingTop: 24, paddingBottom: 34, alignItems: 'center'}}>
        <Text variant="headline" center>{ask.reason}</Text>
        <Text variant="callout" tone="muted" center style={{marginTop: 4}}>
          {bio.word === 'face' ? 'Look at the phone' : 'Touch the sensor'}
        </Text>
        <Pressable accessibilityRole="button" accessibilityLabel={`Simulated ${bio.word}`} testID="simulated-sensor" onPress={touch}
                   style={{marginVertical: 26, width: 104, height: 104, borderRadius: 52, alignItems: 'center',
                     justifyContent: 'center', backgroundColor: matched ? t.c.accent : t.c.surfaceAlt}}>
          <Animated.View style={{position: 'absolute', width: 104, height: 104, borderRadius: 52, borderWidth: 3,
            borderColor: t.c.accent, opacity: pulse.interpolate({inputRange: [0, 1], outputRange: [matched ? 0.8 : 0, 0]}),
            transform: [{scale: pulse.interpolate({inputRange: [0, 1], outputRange: [1, 1.5]})}]}} />
          <Icon name={matched ? 'check' : bio.icon} size={54} color={matched ? t.c.bg : t.c.accent} strokeWidth={1.7} />
        </Pressable>
        <Text variant="caption" tone="faint" center>
          This browser has no {bio.word} sensor, so tap the circle. On a phone, the system asks for your real {bio.word}.
        </Text>
        <Text variant="callout" tone="primary" style={{paddingTop: 18}} onPress={() => close(ask.no)}>Cancel</Text>
      </View>
    </Modal>
  );
}
