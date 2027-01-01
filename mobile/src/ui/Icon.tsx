/**
 * Bilyon line icons: a small original set drawn on a 24x24 grid with round caps, rendered with react-native-svg.
 * Each entry is a list of SVG path strings (stroked) plus optional circles.
 */
import React from 'react';
import Svg, {Circle, Path, Rect} from 'react-native-svg';
import {useTheme} from './theme';

type Glyph = {paths: string[]; circles?: [number, number, number][]; rects?: [number, number, number, number, number][]};

const G: Record<string, Glyph> = {
  home: {paths: ['M4 10.5 12 4l8 6.5', 'M6 9v10a1 1 0 0 0 1 1h3.5v-5.5h3V20H17a1 1 0 0 0 1-1V9']},
  activity: {paths: ['M4 7h16', 'M4 12h10', 'M4 17h7'], circles: [[18, 16.5, 2.5]]},
  send: {paths: ['M7 17 17 7', 'M8.5 7H17v8.5']},
  request: {paths: ['M17 7 7 17', 'M15.5 17H7V8.5']},
  qr: {paths: ['M14 14h2v2h-2z', 'M18 14h2', 'M14 18h2v2', 'M18 18h2v2h-2'],
    rects: [[4, 4, 6, 6, 1.2], [14, 4, 6, 6, 1.2], [4, 14, 6, 6, 1.2]]},
  flick: {paths: ['M13 3 5 13.5h6L10 21l8-10.5h-6L13 3Z']},
  split: {paths: ['M16 20v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 18.5V20', 'M20 20v-1.5a3.5 3.5 0 0 0-2.5-3.35'],
    circles: [[10, 8, 3.5], [16.5, 7.5, 2.5]]},
  grid: {paths: [], rects: [[4, 4, 6.5, 6.5, 1.5], [13.5, 4, 6.5, 6.5, 1.5], [4, 13.5, 6.5, 6.5, 1.5],
    [13.5, 13.5, 6.5, 6.5, 1.5]]},
  user: {paths: ['M5 20a7 7 0 0 1 14 0'], circles: [[12, 8.5, 4]]},
  shield: {paths: ['M12 3.5 5 6.5v5c0 4.3 2.9 7.7 7 9 4.1-1.3 7-4.7 7-9v-5l-7-3Z', 'm9 12 2.2 2.2L15.5 10']},
  key: {paths: ['m14.5 9.5 6-6', 'm18.5 5.5 2 2', 'm16.5 7.5 1.5 1.5'], circles: [[9, 15, 5]]},
  phone: {paths: ['M11 18h2'], rects: [[7, 3, 10, 18, 2.2]]},
  offline: {paths: ['M3 3l18 18', 'M8.5 16.5a5 5 0 0 1 7 0', 'M5 12.6a10 10 0 0 1 4.2-2.4', 'M19 12.6a10 10 0 0 0-2.3-1.6',
    'M2 8.8a15 15 0 0 1 4-2.6', 'M22 8.8a15 15 0 0 0-10-3.8'], circles: [[12, 20, 0.6]]},
  globe: {paths: ['M3.5 12h17', 'M12 3.5c2.4 2.5 3.6 5.3 3.6 8.5s-1.2 6-3.6 8.5c-2.4-2.5-3.6-5.3-3.6-8.5S9.6 6 12 3.5Z'],
    circles: [[12, 12, 8.5]]},
  swap: {paths: ['M7 4 4 7l3 3', 'M4 7h12', 'M17 20l3-3-3-3', 'M20 17H8']},
  link: {paths: ['M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7L11.6 6.7', 'M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1.4-1.4']},
  bell: {paths: ['M6 16V11a6 6 0 1 1 12 0v5l1.5 2h-15L6 16Z', 'M10 20.5a2.2 2.2 0 0 0 4 0']},
  settings: {paths: ['M12 2.8v2.4', 'M12 18.8v2.4', 'M2.8 12h2.4', 'M18.8 12h2.4', 'm5.5 5.5 1.7 1.7', 'm16.8 16.8 1.7 1.7',
    'm5.5 18.5 1.7-1.7', 'm16.8 7.2 1.7-1.7'], circles: [[12, 12, 4]]},
  chevronRight: {paths: ['m9.5 6 6 6-6 6']},
  chevronLeft: {paths: ['m14.5 6-6 6 6 6']},
  chevronDown: {paths: ['m6 9.5 6 6 6-6']},
  close: {paths: ['M6 6l12 12', 'M18 6 6 18']},
  check: {paths: ['m5 12.5 4.5 4.5L19 7.5']},
  plus: {paths: ['M12 5v14', 'M5 12h14']},
  copy: {paths: ['M15 8V5.5A1.5 1.5 0 0 0 13.5 4h-8A1.5 1.5 0 0 0 4 5.5v8A1.5 1.5 0 0 0 5.5 15H8'],
    rects: [[9, 9, 11, 11, 1.8]]},
  share: {paths: ['M12 15V3.5', 'm7.5 8 4.5-4.5L16.5 8', 'M6 12H5v8h14v-8h-1']},
  clock: {paths: ['M12 7.5V12l3 2'], circles: [[12, 12, 8.5]]},
  lock: {paths: ['M8 10V7.5a4 4 0 0 1 8 0V10'], rects: [[5, 10, 14, 10, 2]]},
  alert: {paths: ['M12 8.5v4.5', 'M12 16.5v.2', 'M10.3 4.2 3 17.5A2 2 0 0 0 4.7 20.5h14.6a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0Z']},
  logout: {paths: ['M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4', 'M10 16l-4-4 4-4', 'M6 12h10']},
  refresh: {paths: ['M19.5 12A7.5 7.5 0 1 1 17 6.4', 'M19.5 4v4.5H15']},
  moon: {paths: ['M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10Z']},
  search: {paths: ['m20 20-4.2-4.2'], circles: [[10.5, 10.5, 6.5]]},
  backspace: {paths: ['M8.5 5H19a1.5 1.5 0 0 1 1.5 1.5v11A1.5 1.5 0 0 1 19 19H8.5L3 12l5.5-7Z', 'm11 9.5 5 5', 'm16 9.5-5 5']},
  sparkle: {paths: ['M12 3.5 13.8 9 19.5 10.8 13.8 12.6 12 18.5 10.2 12.6 4.5 10.8 10.2 9 12 3.5Z']},
  cpu: {paths: ['M9 2.5v3', 'M15 2.5v3', 'M9 18.5v3', 'M15 18.5v3', 'M2.5 9h3', 'M2.5 15h3', 'M18.5 9h3', 'M18.5 15h3'],
    rects: [[5.5, 5.5, 13, 13, 2], [9.5, 9.5, 5, 5, 1]]},
  wallet: {paths: ['M4 7.5V17a2 2 0 0 0 2 2h13a1 1 0 0 0 1-1v-3', 'M20 11V8.5a1 1 0 0 0-1-1H5.5A1.5 1.5 0 0 1 4 6v0A1.5 1.5 0 0 1 5.5 4.5H17',
    'M15.5 13h4.5v-2h-4.5a1 1 0 0 0 0 2Z']},
  bank: {paths: ['M4 9.5 12 4.2l8 5.3z', 'M6.5 12.5v5M10.2 12.5v5M13.8 12.5v5M17.5 12.5v5', 'M4.5 20h15']},
  card: {paths: ['M3.5 7A1.5 1.5 0 0 1 5 5.5h14A1.5 1.5 0 0 1 20.5 7v10a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 17z', 'M3.5 10h17', 'M7 15h3']},
  store: {paths: ['M4 9.5 5.5 4h13L20 9.5', 'M4 9.5a2.7 2.7 0 0 0 5.3 0 2.7 2.7 0 0 0 5.4 0 2.7 2.7 0 0 0 5.3 0',
    'M5.5 12v8h13v-8', 'M10 20v-4.5h4V20']},
  receipt: {paths: ['M6 3.5h12v17l-2-1.4-2 1.4-2-1.4-2 1.4-2-1.4-2 1.4v-17Z', 'M9 8h6', 'M9 11.5h6', 'M9 15h3.5']},
  scan: {paths: ['M4 8V5.5A1.5 1.5 0 0 1 5.5 4H8', 'M16 4h2.5A1.5 1.5 0 0 1 20 5.5V8', 'M20 16v2.5a1.5 1.5 0 0 1-1.5 1.5H16',
    'M8 20H5.5A1.5 1.5 0 0 1 4 18.5V16', 'M4 12h16']},
  fingerprint: {paths: ['M7.5 18.5c.9-1.8 1.5-4 1.5-6.5a3 3 0 0 1 6 0c0 1.2-.1 2.4-.3 3.5', 'M12 12c0 3.6-.9 6.4-2.2 8.3',
    'M4.6 15.5c.3-1.1.4-2.3.4-3.5a7 7 0 0 1 12.3-4.6', 'M18.7 10c.2.6.3 1.3.3 2 0 2.5-.4 4.8-1.1 6.8',
    'M14.6 18.3c-.2.8-.5 1.5-.8 2.2']},
  code: {paths: ['m8 8-4 4 4 4', 'm16 8 4 4-4 4', 'm13.5 5-3 14']},
  webhook: {paths: ['M9.5 8.5a3 3 0 1 1 4.6 2.5L12 15', 'M8 13.5 6 17a3 3 0 1 0 5 1.5h4.5', 'M15.5 17.5a3 3 0 1 0-1-5.4L12 8']},
  download: {paths: ['M12 4v11', 'm7.5 10.5 4.5 4.5 4.5-4.5', 'M5 20h14']},
  chart: {paths: ['M4 20h16', 'M7 16v-5', 'M12 16V7', 'M17 16v-8']},
  eye: {paths: ['M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z'], circles: [[12, 12, 3]]},
  undo: {paths: ['M9 14 4.5 9.5 9 5', 'M4.5 9.5H14a5.5 5.5 0 0 1 0 11h-3']},
  dialpad: {paths: [], circles: [[6, 5, 1.2], [12, 5, 1.2], [18, 5, 1.2], [6, 11, 1.2], [12, 11, 1.2], [18, 11, 1.2],
    [6, 17, 1.2], [12, 17, 1.2], [18, 17, 1.2], [12, 22, 1.2]]},
  bolt: {paths: ['M13 3 5 13.5h6L10 21l8-10.5h-6L13 3Z']},
  drop: {paths: ['M12 3.5s6 6.4 6 10.5a6 6 0 0 1-12 0c0-4.1 6-10.5 6-10.5Z']},
  tv: {paths: ['M4 7h16v11H4z', 'm8.5 3 3.5 4 3.5-4', 'M9 21h6']},
  wifi: {paths: ['M2.5 9a14 14 0 0 1 19 0', 'M5.5 12.5a9.5 9.5 0 0 1 13 0', 'M8.7 16a5 5 0 0 1 6.6 0'],
    circles: [[12, 19.5, 1]]},
  idcard: {paths: ['M3 6h18v12H3z', 'M14 10h4', 'M14 13.5h3'], circles: [[8.5, 11, 2]]},
  /** Two phones side by side with a coin between them. */
  touch: {paths: ['M12 9.2v.1', 'M12 14.7v.1'], rects: [[2.6, 4.5, 6.4, 15, 1.9], [15, 4.5, 6.4, 15, 1.9]],
    circles: [[12, 12, 0.95]]},
  face: {paths: ['M4 8V6a2 2 0 0 1 2-2h2', 'M16 4h2a2 2 0 0 1 2 2v2', 'M20 16v2a2 2 0 0 1-2 2h-2', 'M8 20H6a2 2 0 0 1-2-2v-2',
    'M9 9.4v1.2', 'M15 9.4v1.2', 'M12.2 9.6v3.2h-.9', 'M9.2 15.4c1.6 1.3 4 1.3 5.6 0']},
  eyeOff: {paths: ['M4 4l16 16', 'M9.4 5.9A9.6 9.6 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-2.8 3.5',
    'M6.2 7.6A16.6 16.6 0 0 0 2.5 12S6 18.5 12 18.5a9.4 9.4 0 0 0 4-.9', 'M10 10a3 3 0 0 0 4 4']},
  sound: {paths: ['M4 9.5v5h3.2L12 18.5v-13L7.2 9.5H4Z', 'M15.5 9.2a4 4 0 0 1 0 5.6', 'M18 6.8a7.4 7.4 0 0 1 0 10.4']},
  soundOff: {paths: ['M4 9.5v5h3.2L12 18.5v-13L7.2 9.5H4Z', 'm16 9.8 4.4 4.4', 'm20.4 9.8-4.4 4.4']},
  nfc: {paths: ['M6 8.5c1.2 2.2 1.2 4.8 0 7', 'M9.8 6.8c2 3.2 2 7.2 0 10.4', 'M13.6 5c2.8 4.3 2.8 9.7 0 14',
    'M17.4 3.4c3.6 5.3 3.6 11.9 0 17.2']},
  bluetooth: {paths: ['m7 8 10 8-5 4.5v-17L17 8 7 16']},
  people: {paths: ['M3.5 19.5a5.5 5.5 0 0 1 11 0', 'M16.5 14.2a5 5 0 0 1 4 4.8'], circles: [[9, 9, 3.4], [16.4, 8.6, 2.6]]},
  cashout: {paths: ['M12 13V21', 'm8.8 17.9 3.2 3.1 3.2-3.1', 'M6.5 6.5v.1', 'M17.5 11.4v.1'],
    rects: [[3, 3.5, 18, 11, 2]], circles: [[12, 9, 2.1]]},
  headset: {paths: ['M5 14v-2a7 7 0 0 1 14 0v2', 'M19 17.5c0 2-2 3-4.5 3'],
    rects: [[3.6, 13, 3.6, 5.4, 1.5], [16.8, 13, 3.6, 5.4, 1.5]]},
  layers: {paths: ['m12 3.5 8.5 4.5L12 12.5 3.5 8 12 3.5Z', 'm3.5 12 8.5 4.5 8.5-4.5', 'm3.5 16 8.5 4.5 8.5-4.5']},
  calendar: {paths: ['M4 6h16v14H4z', 'M4 10h16', 'M8 3.5v4', 'M16 3.5v4']},
};

export type IconName = keyof typeof G;
export const ICON_NAMES = Object.keys(G) as IconName[];

export function Icon({name, size = 22, color, strokeWidth = 1.8}: {name: IconName; size?: number; color?: string;
  strokeWidth?: number}): React.JSX.Element {
  const t = useTheme();
  const stroke = color ?? t.c.text;
  const g = G[name] as Glyph;
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24" fill="none" accessibilityElementsHidden>
      {g.paths.map((d, i) => (
        <Path key={`p${i}`} d={d} stroke={stroke} strokeWidth={strokeWidth} strokeLinecap="round"
              strokeLinejoin="round" fill="none" />
      ))}
      {(g.circles ?? []).map(([cx, cy, r], i) => (
        <Circle key={`c${i}`} cx={cx} cy={cy} r={r} stroke={stroke} strokeWidth={strokeWidth}
                fill={r < 1 ? stroke : 'none'} />
      ))}
      {(g.rects ?? []).map(([x, y, w, h, rx], i) => (
        <Rect key={`r${i}`} x={x} y={y} width={w} height={h} rx={rx} stroke={stroke} strokeWidth={strokeWidth}
              fill="none" />
      ))}
    </Svg>
  );
}
