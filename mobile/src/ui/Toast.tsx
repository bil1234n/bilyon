import React, {createContext, useCallback, useContext, useEffect, useRef, useState} from 'react';
import {Animated, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {Text} from './components';
import {Icon, IconName} from './Icon';
import {useTheme} from './theme';

type Tone = 'success' | 'danger' | 'info';
interface ToastMsg {
  id: number;
  title: string;
  message?: string;
  tone: Tone;
}

const Ctx = createContext<(t: Omit<ToastMsg, 'id'>) => void>(() => undefined);

export function ToastProvider({children}: {children: React.ReactNode}): React.JSX.Element {
  const [msg, setMsg] = useState<ToastMsg | null>(null);
  const y = useRef(new Animated.Value(-120)).current;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const seq = useRef(0);
  useEffect(() => () => {
    if (timer.current) {
      clearTimeout(timer.current);
    }
  }, []);
  const show = useCallback((m: Omit<ToastMsg, 'id'>) => {
    seq.current += 1;
    setMsg({...m, id: seq.current});
    Animated.spring(y, {toValue: 0, useNativeDriver: true, bounciness: 6}).start();
    if (timer.current) {
      clearTimeout(timer.current);
    }
    timer.current = setTimeout(() => {
      Animated.timing(y, {toValue: -120, duration: 220, useNativeDriver: true}).start(() => setMsg(null));
    }, 3200);
  }, [y]);
  return (
    <Ctx.Provider value={show}>
      {children}
      {msg ? <ToastView msg={msg} y={y} /> : null}
    </Ctx.Provider>
  );
}

function ToastView({msg, y}: {msg: ToastMsg; y: Animated.Value}): React.JSX.Element {
  const t = useTheme();
  const insets = useSafeAreaInsets();
  const icon: IconName = msg.tone === 'success' ? 'check' : msg.tone === 'danger' ? 'alert' : 'bell';
  const color = msg.tone === 'success' ? t.c.success : msg.tone === 'danger' ? t.c.danger : t.c.accent;
  return (
    <Animated.View pointerEvents="none" accessibilityLiveRegion="polite"
                   style={{position: 'absolute', left: 16, right: 16, top: insets.top + 8, transform: [{translateY: y}]}}>
      <View style={{flexDirection: 'row', gap: 12, alignItems: 'center', backgroundColor: t.c.elevated, borderRadius: 18,
        padding: 14, borderWidth: 1, borderColor: t.c.border, ...t.shadow}}>
        <View style={{width: 34, height: 34, borderRadius: 17, alignItems: 'center',
          backgroundColor: msg.tone === 'danger' ? t.c.dangerSoft : t.c.accentSoft,
          justifyContent: 'center'}}>
          <Icon name={icon} size={18} color={color} strokeWidth={2.2} />
        </View>
        <View style={{flex: 1}}>
          <Text variant="callout" style={{fontFamily: t.face.semibold}}>{msg.title}</Text>
          {msg.message ? <Text variant="caption" tone="muted">{msg.message}</Text> : null}
        </View>
      </View>
    </Animated.View>
  );
}

export const useToast = (): ((t: Omit<ToastMsg, 'id'>) => void) => useContext(Ctx);
