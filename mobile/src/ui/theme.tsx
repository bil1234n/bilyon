/**
 * Bilyon design tokens.
 *
 * The palette is the highlands after the rains: white cotton cloth, deep hill green, and the yellow of the Meskel
 * daisy. Yellow is only ever a fill (buttons, the coin) with ink on top, because yellow text on white can't be read
 * in sunlight; links, icons and selected states use the leaf green `accent`. Madder and indigo appear only as
 * threads in the woven band and for their meaning (danger, information).
 */
import React, {createContext, useContext, useEffect, useMemo, useState} from 'react';
import {Appearance, ColorSchemeName, Platform, TextStyle} from 'react-native';

export interface Palette {
  bg: string;
  surface: string;
  surfaceAlt: string;
  elevated: string;
  border: string;
  text: string;
  textMuted: string;
  textFaint: string;
  /** Meskel yellow. A fill, never a text colour. */
  primary: string;
  primaryPressed: string;
  onPrimary: string;
  primarySoft: string;
  /** Leaf green: links, icons, selected and focused states. */
  accent: string;
  accentSoft: string;
  success: string;
  successSoft: string;
  danger: string;
  dangerSoft: string;
  warning: string;
  warningSoft: string;
  info: string;
  infoSoft: string;
  /** Deep hill green ground behind balances and the touch screen. */
  hero: string;
  heroRaised: string;
  onHero: string;
  onHeroMuted: string;
  overlay: string;
  skeleton: string;
}

const light: Palette = {
  bg: '#FFFFFF',
  surface: '#FFFFFF',
  surfaceAlt: '#F0F4F1',
  elevated: '#FFFFFF',
  border: '#DCE5DF',
  text: '#10271E',
  textMuted: '#51645B',
  textFaint: '#607168',
  primary: '#FFCB05',
  primaryPressed: '#EDB900',
  onPrimary: '#10271E',
  primarySoft: '#FFF3C4',
  accent: '#0A6B48',
  accentSoft: '#E0F1E8',
  success: '#0A6B48',
  successSoft: '#E0F1E8',
  danger: '#B92A1A',
  dangerSoft: '#FBE8E4',
  warning: '#8F4B00',
  warningSoft: '#FDEBD3',
  info: '#23509E',
  infoSoft: '#E5EDF9',
  hero: '#0C3A2B',
  heroRaised: '#164A39',
  onHero: '#FFFFFF',
  onHeroMuted: '#B5CCC1',
  overlay: 'rgba(8,32,24,0.55)',
  skeleton: '#E6ECE8',
};

const dark: Palette = {
  bg: '#0A2018',
  surface: '#0F2A20',
  surfaceAlt: '#16352A',
  elevated: '#143126',
  border: '#254739',
  text: '#F1F6F3',
  textMuted: '#A9BFB4',
  textFaint: '#8CA399',
  primary: '#FFCB05',
  primaryPressed: '#EDB900',
  onPrimary: '#10271E',
  primarySoft: '#3B3A12',
  accent: '#6FDDAA',
  accentSoft: '#174433',
  success: '#6FDDAA',
  successSoft: '#174433',
  danger: '#FF9484',
  dangerSoft: '#46211B',
  warning: '#FFB866',
  warningSoft: '#432C10',
  info: '#9DC0FA',
  infoSoft: '#1B3150',
  hero: '#0F4532',
  heroRaised: '#1A5640',
  onHero: '#FFFFFF',
  onHeroMuted: '#B9D2C6',
  overlay: 'rgba(3,14,10,0.7)',
  skeleton: '#1B3B2F',
};

/** Thread colours of the woven band, on the green ground it is always drawn on. */
export const threads = {ground: '#0C3A2B', yellow: '#FFCB05', cotton: '#FFFFFF', madder: '#FF6B4A', leaf: '#4CC38A',
  indigo: '#8DB3FF'} as const;

export const spacing = {xxs: 2, xs: 4, sm: 8, md: 12, lg: 16, xl: 20, xxl: 24, xxxl: 32, huge: 48} as const;
/** Corners follow what a thing is: fields are nearly square, tiles softer, sheets softest, actions round like coins. */
export const radius = {sm: 8, md: 14, lg: 18, xl: 22, sheet: 28, pill: 999} as const;

/** Six cuts of one family (see modules/bilyon-native/assets/fonts). Wide cuts are for headings and money. */
export const face = {regular: 'BilyonSans-Regular', medium: 'BilyonSans-Medium', semibold: 'BilyonSans-SemiBold',
  bold: 'BilyonSans-Bold', wide: 'BilyonSans-Wide', money: 'BilyonSans-Money'} as const;
const mono = Platform.select({ios: 'Menlo', android: 'monospace', default: 'ui-monospace, Menlo, Consolas, monospace'});

export const type = {
  /** Balances and the amount being paid. Digits keep one width so they don't jump while you type. */
  money: {fontSize: 40, lineHeight: 48, letterSpacing: -1.2, fontFamily: face.money, fontVariant: ['tabular-nums']},
  display: {fontSize: 32, lineHeight: 39, letterSpacing: -0.8, fontFamily: face.wide},
  title: {fontSize: 25, lineHeight: 31, letterSpacing: -0.5, fontFamily: face.wide},
  headline: {fontSize: 19, lineHeight: 25, letterSpacing: -0.2, fontFamily: face.bold},
  subhead: {fontSize: 16, lineHeight: 22, fontFamily: face.semibold},
  body: {fontSize: 16, lineHeight: 23, fontFamily: face.regular},
  callout: {fontSize: 14.5, lineHeight: 20, fontFamily: face.medium},
  caption: {fontSize: 13, lineHeight: 18, fontFamily: face.medium},
  /** Group headings inside a list. Sentence case, no tracking. */
  overline: {fontSize: 13.5, lineHeight: 18, fontFamily: face.semibold},
  /** API keys and codes that get copied character by character, nothing else. */
  mono: {fontSize: 13, lineHeight: 19, fontFamily: mono},
} satisfies Record<string, TextStyle>;

export type TypeVariant = keyof typeof type;
export type ThemePreference = 'system' | 'light' | 'dark';

export interface Theme {
  dark: boolean;
  c: Palette;
  spacing: typeof spacing;
  radius: typeof radius;
  type: typeof type;
  face: typeof face;
  /** Only things that really float (sheets, toasts) cast a shadow. */
  shadow: {shadowColor: string; shadowOpacity: number; shadowRadius: number; shadowOffset: {width: number;
    height: number}; elevation: number};
}

export function makeTheme(isDark: boolean): Theme {
  return {
    dark: isDark,
    c: isDark ? dark : light,
    spacing,
    radius,
    type,
    face,
    shadow: {shadowColor: '#06251A', shadowOpacity: isDark ? 0.4 : 0.16, shadowRadius: 22,
      shadowOffset: {width: 0, height: 10}, elevation: 6},
  };
}

interface ThemeCtx {
  theme: Theme;
  preference: ThemePreference;
  setPreference(p: ThemePreference): void;
}

const Ctx = createContext<ThemeCtx>({theme: makeTheme(false), preference: 'system', setPreference: () => undefined});

export function ThemeProvider({children, initial = 'system', onChange}: {children: React.ReactNode;
  initial?: ThemePreference; onChange?(p: ThemePreference): void}): React.JSX.Element {
  const [preference, setPref] = useState<ThemePreference>(initial);
  const [system, setSystem] = useState<ColorSchemeName>(Appearance.getColorScheme());
  useEffect(() => {
    setPref(initial);
  }, [initial]);
  useEffect(() => {
    const sub = Appearance.addChangeListener(({colorScheme}) => setSystem(colorScheme));
    return () => sub.remove();
  }, []);
  const isDark = preference === 'system' ? system === 'dark' : preference === 'dark';
  const value = useMemo<ThemeCtx>(() => ({
    theme: makeTheme(isDark),
    preference,
    setPreference: p => {
      setPref(p);
      onChange?.(p);
    },
  }), [isDark, preference, onChange]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useTheme = (): Theme => useContext(Ctx).theme;
export const useThemePreference = (): Pick<ThemeCtx, 'preference' | 'setPreference'> => {
  const {preference, setPreference} = useContext(Ctx);
  return {preference, setPreference};
};
