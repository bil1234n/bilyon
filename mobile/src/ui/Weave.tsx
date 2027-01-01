/**
 * The woven band ("tilet"), Bilyon's one ornament. It is not only decoration: on the touch screen the band is drawn
 * from the secure handshake between two phones, so both people see the same five motifs in the same colours. If the
 * bands differ, the phones are not talking to each other.
 *
 * A seed picks each motif's shape (16) and colour pair (4): 6 bits per motif, 30 bits for a band of five.
 */
import React, {useEffect, useMemo, useRef} from 'react';
import {Animated, Easing, StyleProp, View, ViewStyle} from 'react-native';
import Svg, {Path, Rect} from 'react-native-svg';
import {threads} from './theme';

const N = 11; // cells per motif side
const C = 5; // centre cell

type Shape = (dx: number, dy: number, x: number, y: number) => 0 | 1 | 2;
const pick = (a: boolean, b: boolean): 0 | 1 | 2 => (a ? 1 : b ? 2 : 0);

/** Every motif is symmetric both ways, the way a loom draws it. dx, dy are distances from the centre. */
const SHAPES: Shape[] = [
  (dx, dy) => pick(dx + dy === 5 || dx + dy === 4, dx + dy <= 1),
  (dx, dy) => pick(dx + dy >= 2 && dx + dy <= 3, dx + dy === 5 || dx + dy === 0),
  (dx, dy) => pick((dx <= 1 && dy <= 5) || (dy <= 1 && dx <= 5), dx === 4 && dy === 4),
  (dx, dy) => pick((dx === 0 || dy === 0) && dx + dy <= 5, dx === dy && dx <= 3 && dx > 0),
  (dx, dy) => pick(dx <= dy && dy <= 5 && dy >= 1, dx + dy === 0 || (dy === 0 && dx >= 3)),
  (dx, dy) => pick(dy <= dx && dx <= 5 && dx >= 1, dx + dy === 0 || (dx === 0 && dy >= 3)),
  (dx, dy) => pick(dx === dy || dx === dy + 1, dx + dy === 5 && dx !== dy),
  (dx, dy) => pick(Math.max(dx, dy) === 5 || Math.max(dx, dy) === 4, dx + dy <= 2),
  (dx, dy) => pick(Math.max(dx, dy) === 3 || dx + dy === 0, Math.max(dx, dy) === 5 && (dx + dy) % 2 === 0),
  (dx, dy) => pick((dx + dy) % 3 === 2 && dx + dy <= 5, (dx + dy) % 3 === 0 && dx + dy <= 3),
  (dx, dy) => pick(dx + dy <= 5 && (dx + dy) % 2 === 1, dx === 5 && dy === 5),
  (dx, dy) => pick(dx <= 5 && dy <= 5 && (dx === 5 || dx === 2) && dy <= 5 - Math.floor(dx / 2), dy === 0 && dx <= 1),
  (dx, dy) => pick((dy === 5 || dy === 2) && dx <= 5 - Math.floor(dy / 2), dx === 0 && dy <= 1),
  (dx, dy) => pick(Math.max(dx, dy) <= 2, (dx >= 4 && dy <= 1) || (dy >= 4 && dx <= 1)),
  (dx, dy) => pick(dx + dy >= 6 && dx + dy <= 7, dx + dy <= 2),
  (dx, dy) => pick((dx === 1 || dx === 4) && dy <= 4, dy === 5 || (dx === 0 && dy === 0)),
];

const INKS: [string, string][] = [
  [threads.yellow, threads.cotton],
  [threads.cotton, threads.madder],
  [threads.leaf, threads.yellow],
  [threads.madder, threads.yellow],
];

export interface Motif {
  shape: number;
  ink: number;
}

/** Five motifs from a seed. Uses one byte per motif, so pass at least `count` well-mixed bytes (a hash). */
export function motifsFrom(seed: Uint8Array | string, count = 5): Motif[] {
  const bytes = typeof seed === 'string' ? mix(seed, count) : seed;
  return Array.from({length: count}, (_, i) => {
    const b = bytes[i % bytes.length] ?? 0;
    return {shape: b & 15, ink: (b >> 4) & 3};
  });
}

/** Small non-cryptographic spreader for decorative bands (a user's id, a page name). */
function mix(s: string, n: number): Uint8Array {
  let h = 2166136261;
  const out = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    for (const ch of `${s}:${i}`) {
      h = Math.imul(h ^ (ch.codePointAt(0) ?? 0), 16777619) >>> 0;
    }
    out[i] = (h >>> 13) & 0xff;
  }
  return out;
}

/** One path per ink: rows of cells merged into runs, so a motif is two small paths. */
function motifPaths(shape: number): [string, string] {
  const fn = SHAPES[shape % SHAPES.length] as Shape;
  const out: [string, string] = ['', ''];
  for (let y = 0; y < N; y++) {
    let x = 0;
    while (x < N) {
      const v = fn(Math.abs(x - C), Math.abs(y - C), x, y);
      let run = 1;
      while (x + run < N && fn(Math.abs(x + run - C), Math.abs(y - C), x + run, y) === v) {
        run++;
      }
      if (v) {
        out[v - 1] += `M${x} ${y}h${run}v1h-${run}z`;
      }
      x += run;
    }
  }
  return out;
}

const PATHS = SHAPES.map((_, i) => motifPaths(i));

export function MotifTile({motif, size}: {motif: Motif; size: number}): React.JSX.Element {
  const [a, b] = PATHS[motif.shape % PATHS.length] as [string, string];
  const [ia, ib] = INKS[motif.ink % INKS.length] as [string, string];
  return (
    <Svg width={size} height={size} viewBox={`0 0 ${N} ${N}`} shouldRasterizeIOS>
      <Path d={a} fill={ia} />
      <Path d={b} fill={ib} />
    </Svg>
  );
}

/** A horizontal band used as a hem: repeats a person's own motifs across the width. */
export function Hem({seed, width, height = 22, style}: {seed: string; width: number; height?: number;
  style?: StyleProp<ViewStyle>}): React.JSX.Element {
  const motifs = useMemo(() => motifsFrom(seed, 3), [seed]);
  const cell = (height - 6) / N;
  const step = N * cell + cell * 3;
  const count = Math.max(1, Math.ceil(width / step) + 1);
  return (
    <View accessible={false} importantForAccessibility="no-hide-descendants" pointerEvents="none"
          style={[{height, width, overflow: 'hidden', backgroundColor: threads.ground}, style]}>
      <Svg width={width} height={height}>
        <Rect x={0} y={0} width={width} height={1.5} fill={threads.yellow} />
        <Rect x={0} y={height - 1.5} width={width} height={1.5} fill={threads.yellow} />
        {Array.from({length: count}, (_, i) => {
          const m = motifs[i % motifs.length] as Motif;
          const [a, b] = PATHS[m.shape] as [string, string];
          const [ia, ib] = INKS[m.ink] as [string, string];
          const t = `translate(${i * step + 2} 3) scale(${cell})`;
          return (
            <React.Fragment key={i}>
              <Path d={a} fill={ia} transform={t} />
              <Path d={b} fill={ib} transform={t} />
            </React.Fragment>
          );
        })}
      </Svg>
    </View>
  );
}

/**
 * The band along the edge where the phones touch. Dim plain threads while waiting; once connected, the shared motifs
 * weave in from the middle outwards, the same on both phones.
 */
export function EdgeBand({motifs, width = 46, side, onWoven, style}: {motifs: Motif[] | null; width?: number;
  side: 'left' | 'right' | 'top' | 'bottom'; onWoven?(): void; style?: StyleProp<ViewStyle>}): React.JSX.Element {
  const count = 5;
  const upright = side === 'left' || side === 'right';
  const grow = useRef(Array.from({length: count}, () => new Animated.Value(0))).current;
  const wait = useRef(new Animated.Value(0)).current;
  const key = motifs?.map(m => m.shape * 4 + m.ink).join('.') ?? '';
  useEffect(() => {
    if (!key) {
      grow.forEach(v => v.setValue(0));
      const loop = Animated.loop(Animated.sequence([
        Animated.timing(wait, {toValue: 1, duration: 900, easing: Easing.inOut(Easing.quad), useNativeDriver: true}),
        Animated.timing(wait, {toValue: 0, duration: 900, easing: Easing.inOut(Easing.quad), useNativeDriver: true}),
      ]));
      loop.start();
      return () => loop.stop();
    }
    wait.setValue(0);
    Animated.parallel(grow.map((v, i) => Animated.timing(v, {toValue: 1, duration: 260,
      delay: Math.abs(i - 2) * 80, easing: Easing.out(Easing.back(1.6)), useNativeDriver: true})))
      .start(({finished}) => finished && onWoven?.());
    return undefined;
  }, [key, grow, wait, onWoven]);
  const tile = width - 14;
  // The yellow selvedge faces the screen, the leaf thread lies against the other phone.
  const inner = {left: 'borderRightWidth', right: 'borderLeftWidth', top: 'borderBottomWidth',
    bottom: 'borderTopWidth'}[side];
  const thread = upright ? {top: 0, bottom: 0, width: 2} : {left: 0, right: 0, height: 2};
  return (
    <View testID="edge-band" accessibilityLabel={motifs ? 'Shared pattern, the same on both phones' : 'Touch edge'}
          style={[{backgroundColor: threads.ground, overflow: 'hidden', alignItems: 'center', justifyContent: 'center',
            alignSelf: 'stretch', flexDirection: upright ? 'column' : 'row', [inner]: 2, borderColor: threads.yellow},
          upright ? {width} : {height: width}, style]}>
      <Animated.View style={[{position: 'absolute', backgroundColor: threads.leaf, [side]: 5,
        opacity: motifs ? 0.9 : wait.interpolate({inputRange: [0, 1], outputRange: [0.25, 1]})}, thread]} />
      {grow.map((v, i) => (
        <Animated.View key={i} style={{[upright ? 'height' : 'width']: tile + 12, alignItems: 'center',
          justifyContent: 'center', opacity: v,
          transform: [{scale: v.interpolate({inputRange: [0, 1], outputRange: [0.2, 1]})}]}}>
          {motifs ? <MotifTile motif={motifs[i] as Motif} size={tile} /> : null}
        </Animated.View>
      ))}
    </View>
  );
}

/** The same pattern, small and horizontal, for the "both phones show this" line and for receipts. */
export function PatternStrip({motifs, size = 26}: {motifs: Motif[]; size?: number}): React.JSX.Element {
  return (
    <View testID="pattern-strip" accessibilityLabel="Shared pattern" style={{flexDirection: 'row', gap: size / 4,
      backgroundColor: threads.ground, borderRadius: size / 3, padding: size / 4, alignSelf: 'flex-start'}}>
      {motifs.map((m, i) => <MotifTile key={i} motif={m} size={size} />)}
    </View>
  );
}
