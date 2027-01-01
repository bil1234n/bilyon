/**
 * PIN entry: six diamonds that fill like stitches, over a large keypad. The PIN never touches a TextInput, so the
 * OS keyboard, autofill and keyboard-logging IMEs never see it. Wrong PINs shake the row; `busy` freezes input while
 * the server checks.
 *
 * `scramble` shuffles the digits every time (used when you type your PIN on somebody else's phone, where a camera or
 * smudges could give the pattern away) and also turns off the pressed-key highlight.
 */
import React, {useCallback, useEffect, useImperativeHandle, useRef, useState} from 'react';
import {ActivityIndicator, Animated, Pressable, Vibration, View} from 'react-native';
import {randomBytes} from '../lib/bytes';
import {Text} from './components';
import {Icon, IconName} from './Icon';
import {useTheme} from './theme';

export const PIN_LENGTH = 6;

export interface PinPadHandle {
  clear(): void;
  fail(): void;
}

function Stitch({on, error, hero}: {on: boolean; error?: boolean; hero?: boolean}): React.JSX.Element {
  const t = useTheme();
  const v = useRef(new Animated.Value(on ? 1 : 0)).current;
  useEffect(() => {
    Animated.spring(v, {toValue: on ? 1 : 0, useNativeDriver: true, speed: 40, bounciness: on ? 14 : 0}).start();
  }, [on, v]);
  const line = error ? t.c.danger : hero ? 'rgba(255,255,255,0.45)' : t.c.textFaint;
  const fill = error ? t.c.danger : hero ? t.c.primary : t.c.text;
  return (
    <View style={{width: 17, height: 17, borderRadius: 4, borderWidth: 2, borderColor: line,
      transform: [{rotate: '45deg'}], alignItems: 'center', justifyContent: 'center'}}>
      <Animated.View style={{width: 17, height: 17, borderRadius: 4, backgroundColor: fill, opacity: v,
        transform: [{scale: v}]}} />
    </View>
  );
}

export function PinDots({filled, error, hero}: {filled: number; error?: boolean; hero?: boolean}): React.JSX.Element {
  return (
    <View style={{flexDirection: 'row', gap: 20, justifyContent: 'center', paddingVertical: 5}}
          accessibilityLabel={`${filled} of ${PIN_LENGTH} digits`} testID="pin-dots">
      {Array.from({length: PIN_LENGTH}, (_, i) => <Stitch key={i} on={i < filled} error={error} hero={hero} />)}
    </View>
  );
}

const DIGITS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'];

/** Unbiased Fisher-Yates using the platform's secure random numbers. */
export function shuffledDigits(random: (n: number) => Uint8Array = randomBytes): string[] {
  const out = [...DIGITS];
  for (let i = out.length - 1; i > 0; i--) {
    let r = 255;
    const limit = 256 - (256 % (i + 1));
    while (r >= limit) {
      r = random(1)[0] as number;
    }
    const j = r % (i + 1);
    [out[i], out[j]] = [out[j] as string, out[i] as string];
  }
  return out;
}

/** The shared digit grid behind both the PIN pad and the phone-number screen: same keys, same place. */
export function DigitGrid({onDigit, onDelete, left, order = DIGITS, height = 60, highlight = true, tone = 'surface',
  deleteLabel = 'Delete digit'}: {onDigit(d: string): void; onDelete(): void;
  left?: {icon: IconName; label: string; onPress(): void} | null; order?: string[]; height?: number;
  highlight?: boolean; tone?: 'surface' | 'hero'; deleteLabel?: string}): React.JSX.Element {
  const t = useTheme();
  const hero = tone === 'hero';
  const ink = hero ? t.c.onHero : t.c.text;
  const rest = hero ? t.c.heroRaised : t.c.surfaceAlt;
  const down = hero ? '#23614C' : t.c.border;
  const cell = (key: string, content: React.ReactNode, label: string, onPress: (() => void) | null, plain = false) => (
    <View key={key} style={{width: '33.333%', padding: 4}}>
      <Pressable disabled={!onPress} onPress={onPress ?? undefined} accessibilityRole="button"
                 accessibilityLabel={onPress ? label : undefined} accessibilityElementsHidden={!onPress}
                 style={({pressed}) => ({height, borderRadius: 20, alignItems: 'center', justifyContent: 'center',
                   backgroundColor: !onPress ? 'transparent' : pressed && highlight ? down : plain ? 'transparent' : rest})}>
        {content}
      </Pressable>
    </View>
  );
  const digit = (d: string) => cell(d, (
    <Text variant="title" color={ink} style={{fontFamily: t.face.medium, fontSize: 27, lineHeight: 34, letterSpacing: 0}}>
      {d}
    </Text>
  ), `Digit ${d}`, () => onDigit(d));
  return (
    <View style={{flexDirection: 'row', flexWrap: 'wrap', marginHorizontal: -4}}>
      {order.slice(0, 9).map(digit)}
      {cell('left', left ? <Icon name={left.icon} size={28} color={hero ? t.c.primary : t.c.accent} /> : null,
        left?.label ?? '', left?.onPress ?? null, true)}
      {digit(order[9] as string)}
      {cell('back', <Icon name="backspace" size={26} color={ink} />, deleteLabel, onDelete, true)}
    </View>
  );
}

export const PinPad = React.forwardRef(function PinPad({onComplete, busy, error, onBiometric, biometricIcon = 'fingerprint',
  compact, scramble, tone = 'surface'}: {
  onComplete(pin: string): void;
  busy?: boolean;
  error?: string | null;
  onBiometric?(): void;
  biometricIcon?: IconName;
  compact?: boolean;
  scramble?: boolean;
  tone?: 'surface' | 'hero';
}, ref: React.Ref<PinPadHandle>): React.JSX.Element {
  const t = useTheme();
  const [pin, setPin] = useState('');
  const [shaking, setShaking] = useState(false);
  const [order, setOrder] = useState(() => (scramble ? shuffledDigits() : DIGITS));
  const shake = useRef(new Animated.Value(0)).current;
  const pinRef = useRef('');

  const fail = useCallback(() => {
    // Clear at once so the next attempt can start immediately; the shake is purely visual.
    pinRef.current = '';
    setPin('');
    setShaking(true);
    Vibration.vibrate(120);
    if (scramble) {
      setOrder(shuffledDigits());
    }
    Animated.sequence([10, -10, 8, -8, 4, 0].map(v =>
      Animated.timing(shake, {toValue: v, duration: 45, useNativeDriver: true}))).start(() => setShaking(false));
  }, [shake, scramble]);

  useImperativeHandle(ref, () => ({clear: () => {
    pinRef.current = '';
    setPin('');
  }, fail}), [fail]);

  useEffect(() => {
    if (error) {
      fail();
    }
  }, [error, fail]);

  const change = (next: string) => {
    if (busy) {
      return;
    }
    if (shaking) {
      setShaking(false);
    }
    pinRef.current = next;
    setPin(next);
    if (next.length === PIN_LENGTH) {
      onComplete(next);
    }
  };

  return (
    <View>
      <Animated.View style={{transform: [{translateX: shake}], alignItems: 'center'}}>
        <PinDots filled={pin.length} error={shaking && pin.length === 0} hero={tone === 'hero'} />
        <View style={{minHeight: 38, marginTop: 10, justifyContent: 'center'}}>
          {busy ? <ActivityIndicator color={tone === 'hero' ? t.c.onHero : t.c.accent} />
            : error ? <Text variant="caption" color={tone === 'hero' ? '#FFB3A4' : t.c.danger} center
                            testID="pin-error">{error}</Text> : null}
        </View>
      </Animated.View>
      <DigitGrid order={order} height={compact ? 54 : 62} highlight={!scramble} tone={tone}
                 onDigit={d => pinRef.current.length < PIN_LENGTH && change(pinRef.current + d)}
                 onDelete={() => change(pinRef.current.slice(0, -1))}
                 left={onBiometric ? {icon: biometricIcon, label: 'Use biometrics',
                   onPress: () => !busy && onBiometric()} : null} />
    </View>
  );
});
