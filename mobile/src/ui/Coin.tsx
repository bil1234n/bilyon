/** The Bilyon coin and mark, drawn from the same idea: an edge, and coins crossing it. */
import React from 'react';
import {View} from 'react-native';
import Svg, {Circle, Path, Rect} from 'react-native-svg';
import {Text} from './components';
import {face} from './theme';

const RIM = '#E0A800';
const FACE = '#FFCB05';
const LIGHT = '#FFE27A';
const INK = '#10271E';

/** A struck coin: milled rim, raised ring, flat face with the amount. */
export function Coin({size = 132, label, sub}: {size?: number; label?: string; sub?: string}): React.JSX.Element {
  const len = label?.length ?? 0;
  const fs = size * (len > 9 ? 0.135 : len > 7 ? 0.165 : len > 5 ? 0.2 : 0.25);
  return (
    <View accessible accessibilityLabel={label ? `Coin ${label}` : 'Coin'}
          style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}>
      <Svg width={size} height={size} viewBox="0 0 120 120" style={{position: 'absolute'}}>
        <Circle cx={60} cy={60} r={60} fill={RIM} />
        <Circle cx={60} cy={60} r={56.5} fill="none" stroke={INK} strokeOpacity={0.22} strokeWidth={5}
                strokeDasharray="2.2 3.72" />
        <Circle cx={60} cy={60} r={52} fill={FACE} />
        <Path d="M60 12a48 48 0 0 1 48 48" fill="none" stroke={LIGHT} strokeWidth={3} strokeLinecap="round" />
        <Circle cx={60} cy={60} r={43} fill="none" stroke={RIM} strokeWidth={1.6} />
      </Svg>
      {label ? (
        <Text variant="money" color={INK} center numberOfLines={1}
              style={{fontSize: fs, lineHeight: fs * 1.25, letterSpacing: -fs * 0.03}}>{label}</Text>
      ) : <Mark size={size * 0.46} color={INK} />}
      {sub ? <Text variant="caption" color={INK} center numberOfLines={1}
                   style={{fontSize: size * 0.085, lineHeight: size * 0.12, maxWidth: size * 0.62}}>{sub}</Text> : null}
    </View>
  );
}

/** The B: a phone's edge (the bar) with two coins passing through it (the half discs). */
export function Mark({size = 28, color = INK, bar}: {size?: number; color?: string; bar?: string}): React.JSX.Element {
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24" accessibilityLabel="Bilyon">
      <Rect x={4} y={2} width={3.4} height={20} rx={1.7} fill={bar ?? color} />
      <Path d="M9.6 2h2.1a4.7 4.7 0 0 1 0 9.4H9.6z" fill={color} />
      <Path d="M9.6 12.8h3.6a4.6 4.6 0 0 1 0 9.2H9.6z" fill={color} />
    </Svg>
  );
}

export function Wordmark({color, bar, height = 26}: {color: string; bar?: string; height?: number}): React.JSX.Element {
  return (
    <View style={{flexDirection: 'row', alignItems: 'center', gap: height * 0.26}} accessible accessibilityLabel="Bilyon">
      <Mark size={height} color={color} bar={bar} />
      <Text variant="title" color={color} style={{fontFamily: face.wide, fontSize: height * 0.86,
        lineHeight: height * 1.12, letterSpacing: -height * 0.03}}>Bilyon</Text>
    </View>
  );
}
