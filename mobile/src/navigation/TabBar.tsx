import type {BottomTabBarProps} from '@react-navigation/bottom-tabs';
import React from 'react';
import {Pressable, StyleSheet, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {Text} from '../ui/components';
import {Icon, IconName} from '../ui/Icon';
import {useTheme} from '../ui/theme';

const ICONS: Record<string, IconName> = {Home: 'home', Activity: 'receipt', Pay: 'touch', Offline: 'offline',
  Profile: 'user'};

/** Tab bar with the coin in the middle: touch-to-pay is one tap away from anywhere. */
export function TabBar({state, navigation, descriptors}: BottomTabBarProps): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  // On the touch screen the green cloth runs to the very bottom of the phone.
  const touch = state.routes[state.index]?.name === 'Pay';
  const style = StyleSheet.flatten(descriptors[state.routes[state.index]?.key ?? '']?.options.tabBarStyle) as
    {backgroundColor?: string} | undefined;
  const paid = touch && style?.backgroundColor === t.c.primary;
  const ground = paid ? t.c.primary : touch ? t.c.hero : t.c.surface;
  return (
    <View style={{flexDirection: 'row', backgroundColor: ground, borderTopWidth: 1, borderTopColor: paid ? t.c.primary : touch ? t.c.heroRaised : t.c.border,
      paddingBottom: Math.max(insets.bottom, 8), paddingTop: 9}}>
      {state.routes.map((route, index) => {
        const focused = state.index === index;
        const label = (descriptors[route.key]?.options.title ?? route.name) as string;
        const onPress = () => {
          const ev = navigation.emit({type: 'tabPress', target: route.key, canPreventDefault: true});
          if (!focused && !ev.defaultPrevented) {
            navigation.navigate(route.name);
          }
        };
        const ink = paid ? t.c.onPrimary : touch ? (focused ? t.c.onHero : t.c.onHeroMuted) : focused ? t.c.text : t.c.textFaint;
        if (route.name === 'Pay') {
          return (
            <View key={route.key} style={{flex: 1, alignItems: 'center'}}>
              <Pressable accessibilityRole="button" accessibilityLabel="Touch to pay" onPress={onPress}
                         style={({pressed}) => ({marginTop: -30, width: 66, height: 66, borderRadius: 33,
                           backgroundColor: paid ? t.c.onPrimary : pressed ? t.c.primaryPressed : t.c.primary, alignItems: 'center',
                           justifyContent: 'center', borderWidth: 5, borderColor: ground})}>
                <Icon name="touch" size={31} color={paid ? t.c.primary : t.c.onPrimary} strokeWidth={2} />
              </Pressable>
              <Text variant="caption" color={ink} style={{marginTop: -1, fontSize: 12, lineHeight: 16}}>Touch</Text>
            </View>
          );
        }
        return (
          <Pressable key={route.key} accessibilityRole="tab" accessibilityState={{selected: focused}}
                     accessibilityLabel={label} onPress={onPress} style={{flex: 1, alignItems: 'center', gap: 3}}>
            <Icon name={ICONS[route.name] ?? 'home'} size={25} color={ink} strokeWidth={focused ? 2.3 : 1.8} />
            <Text variant="caption" color={ink} style={{fontSize: 12, lineHeight: 16}}>{label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}
