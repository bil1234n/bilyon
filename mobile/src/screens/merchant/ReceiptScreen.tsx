import React, {useEffect, useRef} from 'react';
import {Animated, Share, View} from 'react-native';
import {stamp} from '../../lib/format';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {Button, Card, Divider, Screen, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {useTheme} from '../../ui/theme';
import {Detail} from './CheckoutScreen';

/** Telebirr-style receipt after paying a merchant: big tick, amount, reference numbers, share. */
export function ReceiptScreen({navigation, route}: MainScreenProps<'Receipt'>): React.JSX.Element {
  const t = useTheme();
  const p = route.params.payment;
  const scale = useRef(new Animated.Value(0.4)).current;
  useEffect(() => {
    Animated.spring(scale, {toValue: 1, useNativeDriver: true, bounciness: 14, speed: 10}).start();
  }, [scale]);
  const when = stamp(p.paid_at ?? p.created_at);
  const amount = formatMinor(p.amount, p.currency);
  const held = p.status === 'authorized';

  const share = () => Share.share({message: [`Bilyon receipt`, `${held ? `Set aside ${amount} for` : `Paid ${amount} to`} ${p.merchant.name}`,
    `Till: ${p.merchant.short_code}`, `Reference: ${p.ref_id}`, `Date: ${when}`].join('\n')});

  return (
    <Screen footer={(
      <View style={{gap: 10}}>
        <Button title="Done" onPress={() => navigation.popToTop()} />
        <Button title="Share receipt" kind="ghost" icon="share" onPress={share} />
      </View>
    )}>
      <View style={{alignItems: 'center', marginTop: 30}}>
        <Animated.View style={{transform: [{scale}], width: 88, height: 88, borderRadius: 44,
          backgroundColor: t.c.successSoft, alignItems: 'center', justifyContent: 'center'}}>
          <Icon name="check" size={46} color={t.c.success} strokeWidth={2.6} />
        </Animated.View>
        <Text variant="headline" style={{marginTop: 18}}>{held ? 'Set aside' : 'Paid'}</Text>
        <Text variant="display" style={{marginTop: 6}} testID="receipt-amount">{amount}</Text>
        <Text variant="callout" tone="muted">{held ? 'for' : 'to'} {p.merchant.name}</Text>
        {held ? (
          <Text variant="callout" tone="muted" center style={{marginTop: 12, maxWidth: 300}}>
            They charge up to this amount within a week. We'll tell you when they do, and the rest comes back to you.
          </Text>
        ) : null}
      </View>
      <Card style={{marginTop: 28}}>
        <Detail label="Shop" value={`${p.merchant.name}, ${p.merchant.short_code}`} />
        <Divider />
        <Detail label="Receipt no." value={p.ref_id} mono />
        <Divider />
        <Detail label="Date" value={when} />
        {p.title ? (<><Divider /><Detail label="For" value={p.title} /></>) : null}
        <Divider />
        <Detail label="Fee" value="Free" />
      </Card>
    </Screen>
  );
}
