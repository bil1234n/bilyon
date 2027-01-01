/**
 * Everything before you unlock sits on the green cloth; once you're in, the app is white cotton. The keypad keeps the
 * same place from phone number to PIN, so signing in feels like one screen, not five.
 */
import React from 'react';
import {ScrollView, StatusBar, useWindowDimensions, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {useApp} from '../../state/AppContext';
import {IconButton, Text} from '../../ui/components';
import {Wordmark} from '../../ui/Coin';
import {useTheme} from '../../ui/theme';
import {Hem} from '../../ui/Weave';

export function AuthShell({title, titleTestID, message, onBack, right, above, children, pad, action,
  seed = 'bilyon'}: {
  title: string; titleTestID?: string; message?: React.ReactNode; onBack?(): void; right?: React.ReactNode;
  /** Sits above the title (an avatar, for people we know). */
  above?: React.ReactNode; children?: React.ReactNode; /** Fixed to the bottom: keypad and actions. */
  pad?: React.ReactNode; /** What sits under the keypad. The slot keeps its height so the keys never move. */
  action?: React.ReactNode; seed?: string;
}): React.JSX.Element {
  const t = useTheme();
  const {testSystem} = useApp();
  const insets = useSafeAreaInsets();
  const {width, height} = useWindowDimensions();
  const short = height < 700;
  return (
    <View style={{flex: 1, backgroundColor: t.c.hero}}>
      <StatusBar barStyle="light-content" backgroundColor={t.c.hero} />
      <View style={{flexDirection: 'row', alignItems: 'center', minHeight: 48, paddingHorizontal: 20,
        marginTop: insets.top + 6}}>
        {onBack ? <IconButton icon="chevronLeft" label="Back" tone="hero" onPress={onBack} /> : (
          <Wordmark color={t.c.onHero} bar={t.c.primary} height={25} />
        )}
        <View style={{flex: 1}} />
        {testSystem ? <Text variant="callout" color={t.c.primary}>Test system</Text> : null}
        {right}
      </View>
      <ScrollView keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false}
                  contentContainerStyle={{paddingHorizontal: 24, paddingTop: short ? 10 : 26, paddingBottom: 16,
                    flexGrow: 1}}>
        {above}
        <Text variant="display" color={t.c.onHero} testID={titleTestID}
              style={short ? {fontSize: 27, lineHeight: 33} : undefined}>{title}</Text>
        {message ? <Text color={t.c.onHeroMuted} style={{marginTop: 8}}>{message}</Text> : null}
        {children}
      </ScrollView>
      <View style={{paddingHorizontal: 20}}>
        {pad}
        <View style={{height: 112, paddingTop: 10}}>{action}</View>
      </View>
      <Hem seed={seed} width={width} height={20} style={{marginBottom: insets.bottom}} />
    </View>
  );
}

/** A quiet text action under the keypad. */
export function PadLink({label, onPress, muted = true}: {label: string; onPress?(): void; muted?: boolean}):
  React.JSX.Element {
  const t = useTheme();
  return (
    <Text variant="callout" center color={muted ? t.c.onHeroMuted : t.c.primary} onPress={onPress}
          style={{paddingVertical: 12}}>{label}</Text>
  );
}
