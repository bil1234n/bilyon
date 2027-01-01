import React from 'react';
import {Pressable, View} from 'react-native';
import {AmountKey, groupDisplay} from '../lib/amountInput';
import {currencySymbol, MINOR_UNITS} from '../lib/money';
import {Text} from './components';
import {Icon} from './Icon';
import {useTheme} from './theme';

/** The amount being typed. The figure shrinks as it grows so it always fits on one line. */
export function AmountDisplay({value, currency, caption, onCurrencyPress, tone = 'surface', align = 'center'}: {
  value: string; currency: string; caption?: string; onCurrencyPress?(): void; tone?: 'surface' | 'hero';
  align?: 'center' | 'left'}): React.JSX.Element {
  const t = useTheme();
  const hero = tone === 'hero';
  const text = groupDisplay(value);
  const size = text.length > 11 ? 34 : text.length > 8 ? 42 : text.length > 6 ? 50 : 60;
  const empty = value === '0';
  const ink = hero ? t.c.onHero : t.c.text;
  const muted = hero ? t.c.onHeroMuted : t.c.textMuted;
  return (
    <View style={{alignItems: align === 'center' ? 'center' : 'flex-start', paddingVertical: 8}}>
      <View style={{flexDirection: 'row', alignItems: 'flex-end'}}>
        <Text variant="money" color={muted} style={{fontSize: size * 0.42, lineHeight: size * 0.62, marginRight: 8,
          letterSpacing: -0.4, marginBottom: size * 0.13}}>{currencySymbol(currency)}</Text>
        <Text variant="money" testID="amount-display" color={empty ? muted : ink}
              style={{fontSize: size, lineHeight: size * 1.18, letterSpacing: -size * 0.03}}>{text}</Text>
      </View>
      {onCurrencyPress ? (
        <Pressable onPress={onCurrencyPress} accessibilityRole="button" accessibilityLabel={`Currency ${currency}`}
                   style={{flexDirection: 'row', alignItems: 'center', gap: 4, marginTop: 4, paddingHorizontal: 12,
                     height: 32, borderRadius: 16, backgroundColor: hero ? t.c.heroRaised : t.c.surfaceAlt}}>
          <Text variant="callout" color={ink}>{currency}</Text>
          <Icon name="chevronDown" size={16} color={muted} />
        </Pressable>
      ) : null}
      {caption ? <Text variant="callout" color={muted} style={{marginTop: 6}}>{caption}</Text> : null}
    </View>
  );
}

const KEYS: AmountKey[] = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '.', '0', 'back'];

export function Keypad({onKey, currency, tone = 'surface', height = 58, whole}: {onKey(k: AmountKey): void; currency: string;
  tone?: 'surface' | 'hero'; height?: number; /** No santims, for example cash from an agent. */ whole?: boolean}): React.JSX.Element {
  const t = useTheme();
  const hero = tone === 'hero';
  const ink = hero ? t.c.onHero : t.c.text;
  const noDecimals = whole || (MINOR_UNITS[currency] ?? 2) === 0;
  return (
    <View style={{flexDirection: 'row', flexWrap: 'wrap'}}>
      {KEYS.map(k => {
        const hidden = k === '.' && noDecimals;
        return (
          <Pressable key={k} disabled={hidden} onPress={() => onKey(k)} accessibilityRole="button"
                     accessibilityLabel={k === 'back' ? 'Delete' : k === '.' ? 'Decimal point' : k}
                     style={({pressed}) => ({width: '33.333%', height, alignItems: 'center', justifyContent: 'center',
                       borderRadius: 20, backgroundColor: pressed ? (hero ? t.c.heroRaised : t.c.surfaceAlt)
                         : 'transparent'})}>
            {hidden ? null : k === 'back' ? <Icon name="backspace" size={26} color={ink} />
              : <Text variant="title" color={ink} style={{fontFamily: t.face.medium, fontSize: 27, lineHeight: 34,
                letterSpacing: 0}}>{k}</Text>}
          </Pressable>
        );
      })}
    </View>
  );
}
