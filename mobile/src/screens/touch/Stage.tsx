/**
 * The moving parts of touch-to-pay. The money is one coin: it waits half through the edge of the paying phone, crosses
 * when the payment is confirmed, and lands on the other phone, whose whole screen then turns yellow. A shopkeeper can
 * tell from three metres away that they've been paid, and a screenshot can't do it.
 */
import React, {useEffect, useRef, useState} from 'react';
import {Animated, Easing, LayoutChangeEvent, Pressable, StyleSheet, View} from 'react-native';
import type {Side} from '../../touch/radio';
import {Coin} from '../../ui/Coin';
import {Icon, IconName} from '../../ui/Icon';
import {useReducedMotion} from '../../ui/motion';
import {useTheme} from '../../ui/theme';

export type CoinAt = 'center' | 'edge' | 'gone';
const AT: Record<CoinAt, number> = {center: 0, edge: 1, gone: 2};
export const CROSSING_MS = 420;

export function CoinStage({side, at, size, label, icon, onPress, pressLabel, slot, delay = 0, busy, onCenter}: {
  side: Side; at: CoinAt; size: number; label?: string; /** Drawn on the coin before there's an amount. */ icon?: IconName;
  onPress?(): void; pressLabel?: string; /** An empty place at the edge, waiting for a coin. */ slot?: boolean;
  delay?: number; busy?: boolean; /** Where the coin's middle is, down from the top of the pane. */ onCenter?(y: number): void;
}): React.JSX.Element {
  const t = useTheme();
  const reduced = useReducedMotion();
  const [box, setBox] = useState({w: 0, h: 0});
  const pos = useRef(new Animated.Value(AT[at])).current;
  const press = useRef(new Animated.Value(1)).current;
  const from = useRef(at);

  useEffect(() => {
    const landing = from.current === 'gone' && at === 'center';
    from.current = at;
    Animated.timing(pos, {toValue: AT[at], duration: reduced ? 1 : at === 'gone' ? CROSSING_MS : 460, delay,
      easing: at === 'gone' ? Easing.in(Easing.cubic) : landing ? Easing.out(Easing.back(1.15)) : Easing.out(Easing.cubic),
      useNativeDriver: true}).start();
  }, [at, pos, delay, reduced]);

  const upright = side === 'left' || side === 'right';
  const sign = side === 'right' || side === 'bottom' ? 1 : -1;
  const half = (upright ? box.w : box.h) / 2;
  const travel = pos.interpolate({inputRange: [0, 1, 2], outputRange: [0, sign * half, sign * (half + size * 0.75)]});
  const turn = pos.interpolate({inputRange: [0, 2], outputRange: ['0deg', sign > 0 ? '200deg' : '-200deg']});
  const shift = upright ? {translateX: travel} : {translateY: travel};

  return (
    <View style={{flex: 1, alignItems: 'center', justifyContent: 'center'}} pointerEvents="box-none"
          onLayout={(e: LayoutChangeEvent) => {
            const {width: w, height: h, y} = e.nativeEvent.layout;
            setBox({w, h});
            onCenter?.(y + h / 2);
          }}>
      {slot && box.w ? (
        <View pointerEvents="none" style={{position: 'absolute', width: size, height: size, borderRadius: size / 2,
          borderWidth: 2.5, borderStyle: 'dashed', borderColor: t.c.onHeroMuted, opacity: 0.7,
          transform: [upright ? {translateX: sign * half} : {translateY: sign * half}]}} />
      ) : null}
      <Animated.View style={{opacity: box.w ? 1 : 0, transform: [shift, {scale: press}]}}>
        <Pressable disabled={!onPress || busy} onPress={onPress} accessibilityRole={onPress ? 'button' : 'image'}
                   accessibilityLabel={pressLabel ?? (label ? `Coin ${label}` : 'Coin')} testID="coin"
                   onPressIn={() => Animated.spring(press, {toValue: 0.95, useNativeDriver: true, speed: 50,
                     bounciness: 0}).start()}
                   onPressOut={() => Animated.spring(press, {toValue: 1, useNativeDriver: true, speed: 30}).start()}>
          <Animated.View style={{transform: [{rotate: label ? '0deg' : turn}]}}>
            {icon && !label ? (
              <View>
                <Coin size={size} label=" " />
                <View style={[StyleSheet.absoluteFill, {alignItems: 'center', justifyContent: 'center'}]}>
                  <Icon name={icon} size={size * 0.44} color={t.c.onPrimary} strokeWidth={1.5} />
                </View>
              </View>
            ) : <Coin size={size} label={label} />}
          </Animated.View>
        </Pressable>
      </Animated.View>
    </View>
  );
}

/** Yellow spreading over the whole screen from where the coin landed. */
export function Flood({on, delay = 0, origin, onFull, children}: {on: boolean; delay?: number;
  /** Where the coin is: pixels from the top. */ origin: number; onFull?(): void; children: React.ReactNode}):
  React.JSX.Element | null {
  const t = useTheme();
  const reduced = useReducedMotion();
  const [box, setBox] = useState({w: 0, h: 0});
  const done = useRef(onFull);
  done.current = onFull;
  const grow = useRef(new Animated.Value(0)).current;
  const show = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    if (!on) {
      grow.setValue(0);
      show.setValue(0);
    } else if (box.w) {
      Animated.sequence([
        Animated.delay(delay),
        Animated.timing(grow, {toValue: 1, duration: reduced ? 1 : 520, easing: Easing.inOut(Easing.cubic),
          useNativeDriver: true}),
        Animated.timing(show, {toValue: 1, duration: 180, useNativeDriver: true}),
      ]).start();
      const full = setTimeout(() => done.current?.(), delay + (reduced ? 0 : 430));
      return () => clearTimeout(full);
    }
    return undefined;
  }, [on, box.w, delay, grow, show, reduced]);
  if (!on) {
    return null;
  }
  const d = 2 * Math.hypot(box.w, box.h);
  return (
    <View style={[StyleSheet.absoluteFill, {overflow: 'hidden'}]} pointerEvents="box-none" testID="flood"
          onLayout={e => setBox({w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height})}>
      {box.w ? (
        <Animated.View style={{position: 'absolute', width: d, height: d, borderRadius: d / 2, left: box.w / 2 - d / 2,
          top: origin - d / 2, backgroundColor: t.c.primary, transform: [{scale: grow}]}} />
      ) : null}
      <Animated.View style={[StyleSheet.absoluteFill, {opacity: show}]}>{children}</Animated.View>
    </View>
  );
}

/** The last minute of a fingerprint match, as a line running out. */
export function RunningOut({until, total}: {until: number; total: number}): React.JSX.Element {
  const t = useTheme();
  const left = useRef(new Animated.Value(1)).current;
  useEffect(() => {
    const ms = Math.max(0, until - Date.now());
    left.setValue(ms / total);
    const a = Animated.timing(left, {toValue: 0, duration: ms, easing: Easing.linear, useNativeDriver: true});
    a.start();
    return () => a.stop();
  }, [until, total, left]);
  return (
    <View style={{height: 4, borderRadius: 2, backgroundColor: t.c.heroRaised, overflow: 'hidden'}}
          accessibilityLabel="Time left to touch">
      <Animated.View style={{height: 4, borderRadius: 2, backgroundColor: t.c.primary, transformOrigin: 'left',
        transform: [{scaleX: left}]}} />
    </View>
  );
}
