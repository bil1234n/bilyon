/**
 * Six boxes for an SMS code, backed by one hidden TextInput so iOS "From Messages" and Android SMS autofill
 * (textContentType / autoComplete = one-time-code) fill all six at once. Digits normally come from our own keypad.
 */
import React, {useRef} from 'react';
import {Pressable, TextInput, View} from 'react-native';
import {Text} from './components';
import {useTheme} from './theme';

export function OtpInput({value, onChange, error, autoFocus = true, tone = 'surface', length = 6}: {value: string;
  onChange(v: string): void; error?: boolean; autoFocus?: boolean; tone?: 'surface' | 'hero'; length?: number}):
  React.JSX.Element {
  const t = useTheme();
  const hero = tone === 'hero';
  const input = useRef<TextInput>(null);
  return (
    <Pressable onPress={() => input.current?.focus()} accessibilityLabel="SMS code" testID="otp-boxes">
      <View style={{flexDirection: 'row', gap: 8}}>
        {Array.from({length}, (_, i) => {
          const ch = value[i] ?? '';
          const active = i === value.length;
          const rest = hero ? t.c.heroRaised : t.c.surfaceAlt;
          return (
            <View key={i} style={{flex: 1, height: 60, borderRadius: t.radius.md, borderWidth: 2, alignItems: 'center',
              justifyContent: 'center', backgroundColor: rest,
              borderColor: error ? (hero ? '#FF9484' : t.c.danger) : active ? (hero ? t.c.primary : t.c.accent) : rest}}>
              <Text variant="money" color={hero ? t.c.onHero : t.c.text} style={{fontSize: 26, lineHeight: 34}}>{ch}</Text>
            </View>
          );
        })}
      </View>
      <TextInput ref={input} value={value} autoFocus={autoFocus} keyboardType="number-pad" maxLength={length}
                 showSoftInputOnFocus={!hero} inputMode={hero ? 'none' : 'numeric'}
                 textContentType="oneTimeCode" autoComplete="sms-otp" accessibilityLabel="SMS code input"
                 testID="otp-input" onChangeText={v => onChange(v.replace(/\D/g, '').slice(0, length))}
                 style={{position: 'absolute', opacity: 0, width: 1, height: 1}} caretHidden />
    </Pressable>
  );
}
