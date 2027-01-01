/**
 * Everyone at the table shakes their phone at the same moment. The server matches the shakes by time (corrected for
 * each phone's clock) and place, and the person with the bill gets the names. Nothing is asked for or paid here.
 */
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {Animated, Easing, View} from 'react-native';
import {config} from '../../config';
import {ShakeDetector, ShakeEvent} from '../../gestures/shake';
import {shakeProfile} from '../../simulator/SensorSimulator';
import {useApp} from '../../state/AppContext';
import {Button, Sheet, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {useReducedMotion} from '../../ui/motion';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';

type State = {step: 'ready' | 'matching'} | {step: 'alone' | 'joined'; who?: string} | {step: 'error'; text: string};

export function ShakeSheet({visible, total, onClose, onFound}: {visible: boolean; /** Null when joining somebody else's bill. */
  total: number | null; onClose(): void; onFound(people: {handle: string; name: string}[]): void}): React.JSX.Element {
  const t = useTheme();
  const {api, hardware, simulator, session} = useApp();
  const [state, setState] = useState<State>({step: 'ready'});
  const swing = useRef(new Animated.Value(0)).current;
  const still = useReducedMotion();
  const offset = useRef(0);
  const me = session?.user.handle;
  const simulated = hardware.motion !== undefined && hardware.mode === 'simulator';

  const report = useCallback(async (ev: ShakeEvent) => {
    hardware.haptics.play('impact');
    setState({step: 'matching'});
    try {
      const place = await hardware.place.current();
      if (!place) {
        setState({step: 'error', text: 'Turn on location so we can tell which table you\'re at, or add people by name.'});
        return;
      }
      // Motion clocks differ between phones, so only the time since the first jolt is taken from them.
      const r = await api.shake({client_ts_ms: Date.now() - (ev.detectedAt - ev.t), clock_offset_ms: offset.current, ...place,
        ...(total ? {total_amount: total, currency: config.defaultCurrency} : {})});
      await new Promise(done => setTimeout(done, Math.max(0, r.closes_at_ms - (Date.now() + offset.current)) + 400));
      const g = await api.splitGroup(r.group_id);
      const others = g.members.filter(m => m.handle !== me);
      if (g.status !== 'CLOSED' || !others.length) {
        setState({step: 'alone'});
      } else if (total) {
        hardware.haptics.play('success');
        onFound(others.map(({handle, name}) => ({handle, name})));
      } else {
        hardware.haptics.play('success');
        setState({step: 'joined', who: others.find(m => m.handle === g.payer)?.name ?? 'your friend'});
      }
    } catch (e) {
      setState({step: 'error', text: errorText(e)});
    }
  }, [api, hardware, me, onFound, total]);

  const listening = visible && state.step === 'ready';
  useEffect(() => {
    if (!listening) {
      return;
    }
    api.clockOffset().then(o => {
      offset.current = o;
    }).catch(() => undefined);
    const det = new ShakeDetector(ev => void report(ev));
    const off = hardware.motion.subscribe(s => det.onMotion(s));
    void hardware.motion.start(100);
    return () => {
      off();
      void hardware.motion.stop();
    };
  }, [listening, api, hardware, report]);
  useEffect(() => {
    if (visible) {
      setState({step: 'ready'});
    }
  }, [visible]);
  useEffect(() => {
    if (!listening || still) {
      swing.setValue(0);
      return;
    }
    const to = (toValue: number, duration: number) => Animated.timing(swing, {toValue, duration, easing: Easing.inOut(Easing.quad),
      useNativeDriver: true});
    const loop = Animated.loop(Animated.sequence([to(1, 90), to(-1, 170), to(1, 170), to(-1, 170), to(0, 100),
      Animated.delay(1100)]));
    loop.start();
    return () => loop.stop();
  }, [listening, still, swing]);

  const text = state.step === 'ready' ? {title: 'Shake your phones together', body: total
    ? 'Everyone opens Split a bill, then you all shake at the same moment.'
    : 'Shake at the same moment as the person who has the bill.'}
    : state.step === 'matching' ? {title: 'Looking around the table', body: 'This takes about a second.'}
      : state.step === 'alone' ? {title: 'Nobody else shook in time', body: 'Count to three out loud and try again.'}
        : state.step === 'joined' ? {title: `You're on ${state.who}'s bill`, body: 'Your share appears here as soon as they send it.'}
          : {title: 'That didn\'t work', body: (state as {text: string}).text};
  const bad = state.step === 'alone' || state.step === 'error';

  return (
    <Sheet visible={visible} onClose={onClose}>
      <View style={{alignItems: 'center', gap: 6, paddingBottom: 18}} testID="shake-sheet">
        <Animated.View style={{width: 92, height: 92, borderRadius: 28, marginTop: 6, marginBottom: 12, alignItems: 'center',
          justifyContent: 'center', backgroundColor: state.step === 'joined' ? t.c.accentSoft : t.c.surfaceAlt,
          transform: [{rotate: swing.interpolate({inputRange: [-1, 1], outputRange: ['-14deg', '14deg']})}]}}>
          <Icon name={state.step === 'joined' ? 'check' : bad ? 'people' : 'phone'} size={44} color={t.c.accent} strokeWidth={1.8} />
        </Animated.View>
        <Text variant="headline" center>{text.title}</Text>
        <Text variant="callout" tone="muted" center>{text.body}</Text>
      </View>
      {bad ? <Button title="Try again" onPress={() => setState({step: 'ready'})} />
        : state.step === 'joined' ? <Button title="Done" onPress={onClose} />
          : simulated && state.step === 'ready' ? (
            <Button title="Pretend to shake" kind="secondary" onPress={() => void simulator.sensors.play(shakeProfile({t0: 0}),
              simulator.sensors.motionBus)} />
          ) : null}
    </Sheet>
  );
}
