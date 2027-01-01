/** The payer's coin. It lifts when the other phone is there, follows a finger, and leaves through the top of the screen. */
import React, {useEffect, useMemo, useRef, useState} from 'react';
import {Animated, Easing, PanResponder, View} from 'react-native';
import {Coin} from '../../ui/Coin';
import {useReducedMotion} from '../../ui/motion';
import {CROSSING_MS} from '../touch/Stage';

export type ThrowAt = 'waiting' | 'ready' | 'gone';

export function ThrowCoin({at, size, label, onPush}: {at: ThrowAt; size: number; label: string; onPush(): void}): React.JSX.Element {
  const reduced = useReducedMotion();
  const y = useRef(new Animated.Value(0)).current;
  const lift = useRef(new Animated.Value(0)).current;
  const [h, setH] = useState(0);
  const now = useRef({at, onPush});
  now.current = {at, onPush};

  useEffect(() => {
    Animated.spring(lift, {toValue: at === 'waiting' ? 0 : 1, speed: 14, bounciness: reduced ? 0 : 10, useNativeDriver: true}).start();
    if (at === 'gone') {
      Animated.timing(y, {toValue: -(h / 2 + size * 1.8), duration: reduced ? 1 : CROSSING_MS, easing: Easing.in(Easing.quad),
        useNativeDriver: true}).start();
    } else {
      Animated.spring(y, {toValue: 0, speed: 16, bounciness: 6, useNativeDriver: true}).start();
    }
  }, [at, h, size, y, lift, reduced]);

  const pan = useMemo(() => {
    const back = (): void => Animated.spring(y, {toValue: 0, speed: 16, bounciness: 6, useNativeDriver: true}).start();
    return PanResponder.create({
      onStartShouldSetPanResponder: () => now.current.at === 'ready',
      onMoveShouldSetPanResponder: (_e, g) => now.current.at === 'ready' && Math.abs(g.dy) > 4,
      onPanResponderMove: (_e, g) => y.setValue(Math.min(24, g.dy)),
      onPanResponderRelease: (_e, g) => {
        const thrown = g.dy < -size * 0.9 || (g.vy < -0.45 && g.dy < -24);
        if (thrown && now.current.at === 'ready') {
          now.current.onPush();
        } else {
          back();
        }
      },
      onPanResponderTerminate: back,
    });
  }, [size, y]);

  return (
    <View style={{flex: 1, alignItems: 'center', justifyContent: 'center', zIndex: 1}} pointerEvents="box-none"
          onLayout={e => setH(e.nativeEvent.layout.height)}>
      <Animated.View {...pan.panHandlers} testID="throw-coin" accessibilityLabel={`Coin ${label}`}
                     style={{transform: [{translateY: y}, {translateY: lift.interpolate({inputRange: [0, 1], outputRange: [0, -14]})},
                       {scale: lift.interpolate({inputRange: [0, 1], outputRange: [0.92, 1]})}],
                       opacity: lift.interpolate({inputRange: [0, 1], outputRange: [0.75, 1], extrapolate: 'clamp'})}}>
        <Coin size={size} label={label} />
      </Animated.View>
    </View>
  );
}
