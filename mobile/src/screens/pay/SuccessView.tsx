import React, {useEffect, useRef} from 'react';
import {Animated, View} from 'react-native';
import {Button, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {useTheme} from '../../ui/theme';

export function SuccessView({title, amount, subtitle, onDone, secondary}: {title: string; amount: string;
  subtitle?: string; onDone(): void; secondary?: {label: string; onPress(): void}}): React.JSX.Element {
  const t = useTheme();
  const scale = useRef(new Animated.Value(0.4)).current;
  useEffect(() => {
    Animated.spring(scale, {toValue: 1, useNativeDriver: true, bounciness: 14, speed: 10}).start();
  }, [scale]);
  return (
    <View style={{flex: 1, alignItems: 'center', justifyContent: 'center', gap: 12, padding: 24}}>
      <Animated.View style={{transform: [{scale}], width: 96, height: 96, borderRadius: 48, backgroundColor: t.c.successSoft,
        alignItems: 'center', justifyContent: 'center', marginBottom: 8}}>
        <Icon name="check" size={48} color={t.c.success} strokeWidth={2.6} />
      </Animated.View>
      <Text variant="headline" center>{title}</Text>
      <Text variant="display" center>{amount}</Text>
      {subtitle ? <Text variant="callout" tone="muted" center>{subtitle}</Text> : null}
      <View style={{alignSelf: 'stretch', gap: 10, marginTop: 24}}>
        <Button title="Done" onPress={onDone} />
        {secondary ? <Button title={secondary.label} kind="ghost" onPress={secondary.onPress} /> : null}
      </View>
    </View>
  );
}
