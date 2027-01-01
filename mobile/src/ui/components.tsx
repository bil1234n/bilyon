/** Bilyon component library: every screen is composed from these themed primitives. */
import React, {useEffect, useRef, useState} from 'react';
import {
  ActivityIndicator,
  Animated,
  Modal,
  Platform,
  Pressable,
  RefreshControlProps,
  ScrollView,
  StyleProp,
  StyleSheet,
  Switch,
  Text as RNText,
  TextInput,
  TextInputProps,
  TextStyle,
  View,
  ViewStyle,
} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {Icon, IconName} from './Icon';
import {Theme, TypeVariant, useTheme} from './theme';
import {Hem} from './Weave';

// ---------------------------------------------------------------- text

export function Text({variant = 'body', color, tone, center, numberOfLines, style, children, selectable,
  testID, onPress, accessibilityLabel}: {
  variant?: TypeVariant; color?: string; tone?: 'muted' | 'faint' | 'primary' | 'success' | 'danger' | 'warning';
  center?: boolean; numberOfLines?: number; style?: StyleProp<TextStyle>; children: React.ReactNode;
  selectable?: boolean; testID?: string; onPress?(): void; accessibilityLabel?: string;
}): React.JSX.Element {
  const t = useTheme();
  const toneColor = tone === 'muted' ? t.c.textMuted : tone === 'faint' ? t.c.textFaint : tone === 'primary'
    ? t.c.accent : tone === 'success' ? t.c.success : tone === 'danger' ? t.c.danger : tone === 'warning'
      ? t.c.warning : t.c.text;
  return (
    <RNText testID={testID} selectable={selectable} numberOfLines={numberOfLines} onPress={onPress}
            suppressHighlighting accessibilityLabel={accessibilityLabel}
            accessibilityRole={onPress ? 'button' : undefined} maxFontSizeMultiplier={1.35}
            style={[t.type[variant], {color: color ?? toneColor}, center && {textAlign: 'center'}, style]}>
      {children}
    </RNText>
  );
}

// ---------------------------------------------------------------- pressables

function usePressScale(): {scale: Animated.Value; onPressIn(): void; onPressOut(): void} {
  const scale = useRef(new Animated.Value(1)).current;
  return {
    scale,
    onPressIn: () => Animated.spring(scale, {toValue: 0.97, useNativeDriver: true, speed: 50, bounciness: 0}).start(),
    onPressOut: () => Animated.spring(scale, {toValue: 1, useNativeDriver: true, speed: 30, bounciness: 6}).start(),
  };
}

type ButtonKind = 'primary' | 'secondary' | 'ghost' | 'danger';

export function Button({title, onPress, kind = 'primary', icon, loading, disabled, size = 'lg', style, testID,
  tone = 'surface'}: {
  title: string; onPress(): void; kind?: ButtonKind; icon?: IconName; loading?: boolean; disabled?: boolean;
  size?: 'md' | 'lg'; style?: StyleProp<ViewStyle>; testID?: string; /** 'hero' when it sits on the green cloth. */
  tone?: 'surface' | 'hero';
}): React.JSX.Element {
  const t = useTheme();
  const press = usePressScale();
  const inactive = disabled || loading;
  const off = disabled && kind === 'primary';
  const hero = tone === 'hero';
  const quiet = hero ? t.c.heroRaised : t.c.surfaceAlt;
  const bg = off ? quiet : kind === 'primary' ? t.c.primary : kind === 'secondary' ? quiet
    : kind === 'danger' ? t.c.dangerSoft : 'transparent';
  const fg = off ? (hero ? '#8DB3A3' : t.c.textFaint) : kind === 'primary' ? t.c.onPrimary
    : kind === 'danger' ? t.c.danger : hero ? t.c.onHero : t.c.text;
  const h = size === 'lg' ? 56 : 44;
  return (
    <Animated.View style={[{transform: [{scale: press.scale}]}, style]}>
      <Pressable testID={testID} accessibilityRole="button" accessibilityLabel={title}
                 accessibilityState={{disabled: !!inactive, busy: !!loading}} disabled={inactive} onPress={onPress}
                 onPressIn={press.onPressIn} onPressOut={press.onPressOut}
                 style={({pressed}) => [styles.button, {backgroundColor: pressed && kind === 'primary'
                   ? t.c.primaryPressed : bg, height: h, borderRadius: h / 2, opacity: disabled && !off ? 0.5 : 1,
                 paddingHorizontal: size === 'lg' ? 24 : 18},
                 kind === 'ghost' && {borderWidth: 1.5, borderColor: hero ? '#3B6B59' : t.c.border}]}>
        {loading ? <ActivityIndicator color={fg} /> : (
          <>
            {icon ? <Icon name={icon} size={size === 'lg' ? 21 : 18} color={fg} strokeWidth={2} /> : null}
            <Text variant={size === 'lg' ? 'subhead' : 'callout'} color={fg} numberOfLines={1}
                  style={{fontFamily: t.face.semibold}}>{title}</Text>
          </>
        )}
      </Pressable>
    </Animated.View>
  );
}

export function IconButton({icon, onPress, label, badge, tone = 'surface', size = 44}: {icon: IconName;
  onPress(): void; label: string; badge?: number; tone?: 'surface' | 'hero' | 'plain'; size?: number}):
  React.JSX.Element {
  const t = useTheme();
  const bg = tone === 'surface' ? t.c.surfaceAlt : tone === 'hero' ? t.c.heroRaised : 'transparent';
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={label} onPress={onPress} hitSlop={8}
               style={({pressed}) => [{width: size, height: size, borderRadius: size / 2, backgroundColor: bg,
                 alignItems: 'center', justifyContent: 'center', opacity: pressed ? 0.7 : 1}]}>
      <Icon name={icon} color={tone === 'hero' ? t.c.onHero : t.c.text} />
      {badge ? (
        <View style={[styles.badge, {backgroundColor: t.c.danger, borderColor: tone === 'hero' ? t.c.hero : t.c.bg}]}>
          <Text variant="caption" color={t.dark ? t.c.bg : '#FFFFFF'} style={{fontSize: 10.5, lineHeight: 13,
            fontFamily: t.face.bold}}>{badge > 9 ? '9+' : badge}</Text>
        </View>
      ) : null}
    </Pressable>
  );
}

export function QuickAction({icon, label, onPress, badge}: {icon: IconName; label: string; onPress(): void;
  badge?: number; tone?: 'primary' | 'success' | 'info' | 'warning'}): React.JSX.Element {
  const t = useTheme();
  const press = usePressScale();
  return (
    <Animated.View style={{flex: 1, transform: [{scale: press.scale}]}}>
      <Pressable accessibilityRole="button" accessibilityLabel={label} onPress={onPress} onPressIn={press.onPressIn}
                 onPressOut={press.onPressOut} style={{alignItems: 'center', gap: 7}}>
        <View style={{width: 58, height: 58, borderRadius: t.radius.lg, backgroundColor: t.c.surfaceAlt,
          alignItems: 'center', justifyContent: 'center'}}>
          <Icon name={icon} color={t.c.accent} size={25} strokeWidth={1.9} />
          {badge ? <View style={{position: 'absolute', top: 8, right: 8, width: 9, height: 9, borderRadius: 5,
            backgroundColor: t.c.danger}} /> : null}
        </View>
        <Text variant="caption" center numberOfLines={1}>{label}</Text>
      </Pressable>
    </Animated.View>
  );
}

// ---------------------------------------------------------------- layout

export function Screen({children, title, subtitle, onBack, right, scroll = true, refreshControl, padded = true,
  footer}: {
  children: React.ReactNode; title?: string; subtitle?: string; onBack?(): void; right?: React.ReactNode;
  scroll?: boolean; refreshControl?: React.ReactElement<RefreshControlProps>; padded?: boolean;
  footer?: React.ReactNode;
}): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  const header = (title || onBack || right) ? (
    <View style={[styles.header, {paddingTop: insets.top + 8}]}>
      {onBack ? <IconButton icon="chevronLeft" label="Back" onPress={onBack} /> : null}
      <View style={{flex: 1}}>
        {title ? <Text variant={onBack ? 'headline' : 'title'}>{title}</Text> : null}
        {subtitle ? <Text variant="callout" tone="muted">{subtitle}</Text> : null}
      </View>
      {right}
    </View>
  ) : <View style={{height: insets.top}} />;
  const pad = padded ? {paddingHorizontal: t.spacing.xl} : null;
  return (
    <View style={{flex: 1, backgroundColor: t.c.bg}}>
      {header}
      {scroll ? (
        <ScrollView contentContainerStyle={[pad, {paddingBottom: footer ? 24 : insets.bottom + 32}]}
                    keyboardShouldPersistTaps="handled" refreshControl={refreshControl}
                    showsVerticalScrollIndicator={false}>
          {children}
        </ScrollView>
      ) : <View style={[{flex: 1}, pad]}>{children}</View>}
      {footer ? <View style={[pad, {paddingBottom: insets.bottom + 12, paddingTop: 8}]}>{footer}</View> : null}
    </View>
  );
}

export function Card({children, style, padded = true, onPress}: {children: React.ReactNode;
  style?: StyleProp<ViewStyle>; padded?: boolean; onPress?(): void}): React.JSX.Element {
  const t = useTheme();
  const base: ViewStyle = {backgroundColor: t.c.surface, borderRadius: t.radius.lg, padding: padded ? t.spacing.lg : 0,
    borderWidth: 1, borderColor: t.c.border};
  if (onPress) {
    return (
      <Pressable onPress={onPress} accessibilityRole="button"
                 style={({pressed}) => [base, pressed && {backgroundColor: t.c.surfaceAlt}, style]}>
        {children}
      </Pressable>
    );
  }
  return <View style={[base, style]}>{children}</View>;
}

export function Section({title, action, onAction, children, style}: {title: string; action?: string; onAction?(): void;
  children: React.ReactNode; style?: StyleProp<ViewStyle>}): React.JSX.Element {
  return (
    <View style={[{marginTop: 30}, style]}>
      <View style={{flexDirection: 'row', alignItems: 'center', marginBottom: 12}}>
        <Text variant="headline" style={{flex: 1}}>{title}</Text>
        {action ? (
          <Pressable onPress={onAction} hitSlop={8} accessibilityRole="button" accessibilityLabel={action}>
            <Text variant="callout" tone="primary">{action}</Text>
          </Pressable>
        ) : null}
      </View>
      {children}
    </View>
  );
}

export function Divider({inset = 0}: {inset?: number}): React.JSX.Element {
  const t = useTheme();
  return <View style={{height: StyleSheet.hairlineWidth, backgroundColor: t.c.border, marginLeft: inset}} />;
}

export function Row({children, gap = 8, style, wrap}: {children: React.ReactNode; gap?: number;
  style?: StyleProp<ViewStyle>; wrap?: boolean}): React.JSX.Element {
  return <View style={[{flexDirection: 'row', alignItems: 'center', gap, flexWrap: wrap ? 'wrap' : 'nowrap'}, style]}>
    {children}</View>;
}

// ---------------------------------------------------------------- data display

/** Dyed-thread tones, all dark enough for white initials (4.5:1 or better). */
const AVATAR_HUES = ['#0A6B48', '#23509E', '#A8331F', '#7A2E62', '#8F4B00', '#0F6472', '#4E5B1C', '#54428E'];

export function avatarColor(seed: string): string {
  let h = 0;
  for (const ch of seed) {
    h = (h * 31 + (ch.codePointAt(0) ?? 0)) >>> 0;
  }
  return AVATAR_HUES[h % AVATAR_HUES.length] as string;
}

export function initials(name: string): string {
  const parts = name.replace(/^@/, '').split(/[\s._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? '?') + (parts[1]?.[0] ?? '')).toUpperCase();
}

export function Avatar({name, size = 44, icon}: {name: string; size?: number; icon?: IconName}): React.JSX.Element {
  const t = useTheme();
  const bg = icon ? t.c.surfaceAlt : avatarColor(name);
  return (
    <View accessibilityLabel={`avatar ${name}`} style={{width: size, height: size, borderRadius: size / 2,
      backgroundColor: bg, alignItems: 'center', justifyContent: 'center'}}>
      {icon ? <Icon name={icon} size={size * 0.48} color={t.c.textMuted} />
        : <Text variant="subhead" color="#FFFFFF" style={{fontSize: size * 0.36, lineHeight: size * 0.5,
          fontFamily: t.face.bold}}>{initials(name)}</Text>}
    </View>
  );
}

export function ListItem({title, subtitle, left, right, value, valueTone, onPress, chevron, testID}: {
  title: string; subtitle?: string; left?: React.ReactNode; right?: React.ReactNode; value?: string;
  valueTone?: 'success' | 'danger' | 'muted'; onPress?(): void; chevron?: boolean; testID?: string;
}): React.JSX.Element {
  const t = useTheme();
  const body = (
    <View style={styles.listItem}>
      {left}
      <View style={{flex: 1, minWidth: 0}}>
        <Text variant="subhead" numberOfLines={2}>{title}</Text>
        {subtitle ? <Text variant="caption" tone="muted" numberOfLines={2}>{subtitle}</Text> : null}
      </View>
      {value ? <Text variant="subhead" tone={valueTone} style={{fontVariant: ['tabular-nums']}}>{value}</Text> : null}
      {right}
      {chevron ? <Icon name="chevronRight" size={18} color={t.c.textFaint} /> : null}
    </View>
  );
  return onPress ? (
    <Pressable testID={testID} accessibilityRole="button" accessibilityLabel={title} onPress={onPress}
               style={({pressed}) => ({opacity: pressed ? 0.6 : 1})}>{body}</Pressable>
  ) : <View testID={testID}>{body}</View>;
}

type PillTone = 'neutral' | 'primary' | 'success' | 'danger' | 'warning' | 'info';

export function Pill({label, tone = 'neutral', icon}: {label: string; tone?: PillTone; icon?: IconName}):
  React.JSX.Element {
  const t = useTheme();
  const map: Record<PillTone, [string, string]> = {
    neutral: [t.c.surfaceAlt, t.c.textMuted], primary: [t.c.accentSoft, t.c.accent],
    success: [t.c.successSoft, t.c.success], danger: [t.c.dangerSoft, t.c.danger],
    warning: [t.c.warningSoft, t.c.warning], info: [t.c.infoSoft, t.c.info],
  };
  const [bg, fg] = map[tone];
  return (
    <View style={{flexDirection: 'row', alignItems: 'center', gap: 5, backgroundColor: bg, borderRadius: 7,
      paddingHorizontal: 8, paddingVertical: 3, alignSelf: 'flex-start'}}>
      {icon ? <Icon name={icon} size={13} color={fg} strokeWidth={2.2} /> : null}
      <Text variant="caption" color={fg}>{label}</Text>
    </View>
  );
}

export function Chip({label, active, onPress}: {label: string; active?: boolean; onPress(): void}):
  React.JSX.Element {
  const t = useTheme();
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={label} accessibilityState={{selected: !!active}}
               onPress={onPress} style={{paddingHorizontal: 14, paddingVertical: 8, borderRadius: 999,
                 backgroundColor: active ? t.c.text : 'transparent', borderWidth: 1.5,
                 borderColor: active ? t.c.text : t.c.border}}>
      <Text variant="callout" color={active ? t.c.bg : t.c.text}>{label}</Text>
    </Pressable>
  );
}

export function Segmented<T extends string>({options, value, onChange, tone = 'surface'}: {options: {value: T;
  label: string}[]; value: T; onChange(v: T): void; tone?: 'surface' | 'hero'}): React.JSX.Element {
  const t = useTheme();
  const hero = tone === 'hero';
  return (
    <View style={{flexDirection: 'row', backgroundColor: hero ? t.c.heroRaised : t.c.surfaceAlt, borderRadius: 24,
      padding: 4}}>
      {options.map(o => {
        const on = o.value === value;
        return (
          <Pressable key={o.value} accessibilityRole="tab" accessibilityLabel={o.label} accessibilityState={{selected: on}}
                     onPress={() => onChange(o.value)}
                     style={{flex: 1, height: 40, borderRadius: 20, alignItems: 'center', justifyContent: 'center',
                       backgroundColor: on ? (hero ? '#FFFFFF' : t.c.text) : 'transparent'}}>
            <Text variant="callout" numberOfLines={1} color={on ? (hero ? '#0C3A2B' : t.c.bg)
              : hero ? t.c.onHeroMuted : t.c.textMuted} style={{fontFamily: t.face.semibold}}>{o.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

export function ProgressBar({value, tone = 'primary'}: {value: number; tone?: 'primary' | 'warning' | 'danger'}):
  React.JSX.Element {
  const t = useTheme();
  const color = tone === 'danger' ? t.c.danger : tone === 'warning' ? t.c.warning : t.c.accent;
  return (
    <View style={{height: 8, borderRadius: 4, backgroundColor: t.c.surfaceAlt, overflow: 'hidden'}}>
      <View style={{height: 8, width: `${Math.max(0, Math.min(1, value)) * 100}%`, backgroundColor: color,
        borderRadius: 4}} />
    </View>
  );
}

/** The green cloth with its woven hem: balances and other headline figures sit on it. One per screen. */
export function HeroCard({children, style, seed = 'bilyon'}: {children: React.ReactNode; style?: StyleProp<ViewStyle>;
  seed?: string}): React.JSX.Element {
  const t = useTheme();
  const [width, setWidth] = useState(0);
  return (
    <View style={[{borderRadius: t.radius.xl, overflow: 'hidden', backgroundColor: t.c.hero}, style]}
          onLayout={e => setWidth(e.nativeEvent.layout.width)}>
      <View style={{padding: 20, paddingBottom: 18}}>{children}</View>
      {width ? <Hem seed={seed} width={width} /> : <View style={{height: 22}} />}
    </View>
  );
}

export function EmptyState({icon, title, message, action, onAction}: {icon: IconName; title: string; message?: string;
  action?: string; onAction?(): void}): React.JSX.Element {
  const t = useTheme();
  return (
    <View style={{alignItems: 'center', paddingVertical: 36, paddingHorizontal: 24, gap: 8}}>
      <View style={{width: 60, height: 60, borderRadius: t.radius.lg, backgroundColor: t.c.surfaceAlt,
        alignItems: 'center', justifyContent: 'center', marginBottom: 4}}>
        <Icon name={icon} size={27} color={t.c.accent} />
      </View>
      <Text variant="subhead" center>{title}</Text>
      {message ? <Text variant="callout" tone="muted" center>{message}</Text> : null}
      {action && onAction ? <Button title={action} kind="secondary" size="md" onPress={onAction}
                                    style={{marginTop: 8}} /> : null}
    </View>
  );
}

export function Skeleton({width = '100%', height = 14, radius: r = 8, style}: {width?: number | `${number}%`;
  height?: number; radius?: number; style?: StyleProp<ViewStyle>}): React.JSX.Element {
  const t = useTheme();
  const pulse = useRef(new Animated.Value(0.5)).current;
  useEffect(() => {
    const loop = Animated.loop(Animated.sequence([
      Animated.timing(pulse, {toValue: 1, duration: 700, useNativeDriver: true}),
      Animated.timing(pulse, {toValue: 0.5, duration: 700, useNativeDriver: true}),
    ]));
    loop.start();
    return () => loop.stop();
  }, [pulse]);
  return <Animated.View style={[{width, height, borderRadius: r, backgroundColor: t.c.skeleton, opacity: pulse}, style]} />;
}

export function SkeletonList({rows = 4}: {rows?: number}): React.JSX.Element {
  return (
    <View style={{gap: 18, paddingVertical: 8}}>
      {Array.from({length: rows}, (_, i) => (
        <Row key={i} gap={12}>
          <Skeleton width={44} height={44} radius={22} />
          <View style={{flex: 1, gap: 8}}>
            <Skeleton width="60%" />
            <Skeleton width="35%" height={10} />
          </View>
          <Skeleton width={60} />
        </Row>
      ))}
    </View>
  );
}

// ---------------------------------------------------------------- inputs

export function TextField({label, error, icon, style, onFocus, onBlur, ...rest}: TextInputProps & {label?: string;
  error?: string | null; icon?: IconName}): React.JSX.Element {
  const t = useTheme();
  const [focused, setFocused] = useState(false);
  return (
    <View style={[{marginBottom: 16}, style as StyleProp<ViewStyle>]}>
      {label ? <Text variant="callout" style={{marginBottom: 7}}>{label}</Text> : null}
      <View style={{flexDirection: 'row', alignItems: rest.multiline ? 'flex-start' : 'center', gap: 10,
        backgroundColor: focused ? t.c.surface : t.c.surfaceAlt, borderRadius: t.radius.md, borderWidth: 2,
        borderColor: error ? t.c.danger : focused ? t.c.accent : t.c.surfaceAlt, paddingHorizontal: 14,
        minHeight: 54, paddingVertical: rest.multiline ? 12 : 0}}>
        {icon ? <Icon name={icon} size={20} color={t.c.textMuted} /> : null}
        <TextInput placeholderTextColor={t.c.textFaint} autoCapitalize="none" autoCorrect={false}
                   accessibilityLabel={label ?? rest.placeholder} selectionColor={t.c.accent} {...rest}
                   onFocus={e => {
                     setFocused(true);
                     onFocus?.(e);
                   }}
                   onBlur={e => {
                     setFocused(false);
                     onBlur?.(e);
                   }}
                   style={[t.type.body, inputReset, {flex: 1, color: t.c.text, paddingVertical: 0, minHeight: 24}]} />
      </View>
      {error ? <Text variant="caption" tone="danger" style={{marginTop: 6}}>{error}</Text> : null}
    </View>
  );
}

/** On is leaf green, like every other selected state. */
export function Toggle({value, onChange, label, disabled}: {value: boolean; onChange(on: boolean): void; label: string;
  disabled?: boolean}): React.JSX.Element {
  const t = useTheme();
  const web = Platform.OS === 'web' ? {activeThumbColor: '#FFFFFF'} : {};
  return <Switch value={value} disabled={disabled} accessibilityLabel={label} onValueChange={onChange} thumbColor="#FFFFFF"
                 trackColor={{true: t.dark ? '#2F9E70' : t.c.accent, false: t.c.border}} {...web} />;
}

/** Browsers draw their own focus ring; the field already shows focus with its border. */
/** A box to tick before going on: "I checked the names". */
export function CheckRow({checked, onChange, label, testID}: {checked: boolean; onChange(on: boolean): void; label: string;
  testID?: string}): React.JSX.Element {
  const t = useTheme();
  return (
    <Pressable accessibilityRole="checkbox" accessibilityState={{checked}} accessibilityLabel={label} testID={testID}
               onPress={() => onChange(!checked)} style={{flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 48}}>
      <View style={{width: 26, height: 26, borderRadius: 8, borderWidth: 2, alignItems: 'center', justifyContent: 'center',
        borderColor: checked ? t.c.primary : t.c.textFaint, backgroundColor: checked ? t.c.primary : 'transparent'}}>
        {checked ? <Icon name="check" size={18} color={t.c.surface} strokeWidth={3} /> : null}
      </View>
      <Text variant="callout" style={{flex: 1}}>{label}</Text>
    </Pressable>
  );
}

export const inputReset = (Platform.OS === 'web' ? {outlineStyle: 'none', borderWidth: 0} : {}) as TextStyle;

export function Banner({tone = 'info', icon = 'alert', title, message}: {tone?: 'info' | 'warning' | 'danger' | 'success';
  icon?: IconName; title: string; message?: string}): React.JSX.Element {
  const t = useTheme();
  const map = {info: [t.c.infoSoft, t.c.info], warning: [t.c.warningSoft, t.c.warning],
    danger: [t.c.dangerSoft, t.c.danger], success: [t.c.successSoft, t.c.success]} as const;
  const [bg, fg] = map[tone];
  return (
    <View accessibilityRole={tone === 'danger' ? 'alert' : undefined} style={{flexDirection: 'row', gap: 12,
      backgroundColor: bg, borderRadius: t.radius.md, padding: 14, marginVertical: 8}}>
      <Icon name={icon} color={fg} size={20} strokeWidth={2} />
      <View style={{flex: 1, gap: 2}}>
        <Text variant="callout" color={fg} style={{fontFamily: t.face.semibold}}>{title}</Text>
        {message ? <Text variant="caption" color={t.c.text}>{message}</Text> : null}
      </View>
    </View>
  );
}

// ---------------------------------------------------------------- overlays

export function Sheet({visible, onClose, title, children}: {visible: boolean; onClose(): void; title?: string;
  children: React.ReactNode}): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <Pressable accessibilityLabel="Close" style={{flex: 1, backgroundColor: t.c.overlay}} onPress={onClose} />
      <View style={{backgroundColor: t.c.elevated, borderTopLeftRadius: t.radius.sheet,
        borderTopRightRadius: t.radius.sheet, padding: 22, paddingTop: 10, paddingBottom: insets.bottom + 22}}>
        <View style={{alignSelf: 'center', width: 36, height: 4, borderRadius: 2, backgroundColor: t.c.border,
          marginBottom: 18}} />
        {title ? <Text variant="title" style={{marginBottom: 12, fontSize: 22, lineHeight: 28}}>{title}</Text> : null}
        {children}
      </View>
    </Modal>
  );
}

export const styles = StyleSheet.create({
  button: {flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 9},
  header: {flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 20, paddingBottom: 14},
  listItem: {flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12},
  badge: {position: 'absolute', top: 4, right: 4, minWidth: 18, height: 18, borderRadius: 9, borderWidth: 2,
    alignItems: 'center', justifyContent: 'center', paddingHorizontal: 3},
});

export type {Theme};
