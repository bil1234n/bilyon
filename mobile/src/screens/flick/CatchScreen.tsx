/** Catching money that somebody across the table is throwing. The coin lands by itself, then the whole screen turns yellow. */
import React, {useEffect, useState} from 'react';
import {Pressable, StatusBar, useWindowDimensions, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import type {IncomingThrow} from '../../api/client';
import {firstName} from '../../lib/format';
import {formatMinor, formatShort} from '../../lib/money';
import {navigationRef} from '../../navigation/ref';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Avatar, Button, IconButton, Sheet, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {useTheme} from '../../ui/theme';
import {CoinStage, Flood} from '../touch/Stage';
import {useRoom} from './room';

/** How long the coin takes to come to rest here before we tell the server it's caught. */
const LANDING_MS = 420;

export function CatchScreen({navigation, route}: MainScreenProps<'Catch'>): React.JSX.Element {
  const {offer} = route.params;
  const t = useTheme();
  const insets = useSafeAreaInsets();
  const {height} = useWindowDimensions();
  const {hardware} = useApp();
  const {state, why, send} = useRoom(offer.session_id);
  const [coinY, setCoinY] = useState(height * 0.4);
  const them = firstName(offer.name);
  const flying = state === 'FLICKED' || state === 'IN_FLIGHT';
  const caught = state === 'CAUGHT';
  const over = state === 'ABORTED' || why !== null;
  const total = formatMinor(offer.amount, offer.currency);

  useEffect(() => {
    if (state === 'IN_FLIGHT') {
      hardware.haptics.play('impact');
      const land = setTimeout(() => send('CAUGHT'), LANDING_MS);
      return () => clearTimeout(land);
    }
    if (state === 'CAUGHT') {
      hardware.haptics.play('success');
    }
    return undefined;
  }, [state, send, hardware]);

  const close = (): void => navigation.goBack();
  return (
    <View style={{flex: 1, backgroundColor: t.c.hero}}>
      <StatusBar barStyle={caught ? 'dark-content' : 'light-content'} backgroundColor={caught ? t.c.primary : t.c.hero} />
      {caught ? null : (
        <View style={{position: 'absolute', top: insets.top + 8, left: 20, zIndex: 1}}>
          <IconButton icon="chevronLeft" label="Back" tone="hero" onPress={close} />
        </View>
      )}
      <CoinStage side="top" at={(flying || caught) && !over ? 'center' : 'gone'} size={Math.min(208, Math.max(132, height * 0.235))}
                 slot={!flying && !caught && !over} label={formatShort(offer.amount, offer.currency)}
                 onCenter={y => setCoinY(y)} />
      <View style={{paddingHorizontal: 24, paddingBottom: insets.bottom + 18, minHeight: 236, gap: 8}}>
        <Text variant="money" color={t.c.onHero}>{total}</Text>
        <Text variant="title" color={t.c.onHero} testID="catch-title">
          {over ? 'Nothing arrived' : flying ? 'Here it comes' : state === 'LOCKED' ? `${them} can throw now` : 'Get ready'}
        </Text>
        <Text color={t.c.onHeroMuted}>
          {over ? stopped(why, them) : flying ? `From ${offer.name}.` : 'Keep this screen open. The coin lands by itself.'}
        </Text>
        <View style={{flex: 1}} />
        <Button title={over ? 'Close' : 'Not now'} kind={over ? 'primary' : 'ghost'} tone="hero" onPress={close} />
      </View>
      <View pointerEvents="box-none" style={{position: 'absolute', left: 0, right: 0, bottom: 0, top: 0}}>
        <Flood on={caught} origin={coinY}>
          <View style={{flex: 1, padding: 24, paddingTop: insets.top + 24, paddingBottom: insets.bottom + 18}} testID="catch-got">
            <View style={{flex: 1, justifyContent: 'center', gap: 4}}>
              <Icon name="check" size={54} color={t.c.onPrimary} strokeWidth={2.6} />
              <Text variant="headline" color={t.c.onPrimary} style={{marginTop: 10}}>You got</Text>
              <Text variant="money" color={t.c.onPrimary} style={{fontSize: 52, lineHeight: 62}} testID="catch-amount">{total}</Text>
              <Text variant="headline" color={t.c.onPrimary}>from {offer.name}</Text>
              <Text color={t.c.onPrimary} style={{marginTop: 8, opacity: 0.85}}>It's in your wallet.</Text>
            </View>
            <Pressable onPress={close} accessibilityRole="button" accessibilityLabel="Done"
                       style={({pressed}) => ({height: 56, borderRadius: 28, alignItems: 'center', justifyContent: 'center',
                         backgroundColor: pressed ? '#1D4033' : t.c.onPrimary})}>
              <Text variant="subhead" color="#FFFFFF">Done</Text>
            </Pressable>
          </View>
        </Flood>
      </View>
    </View>
  );
}

/** Why nothing landed, for the person who was catching. What's in the payer's wallet is not their business. */
function stopped(reason: string | null, them: string): string {
  switch (reason) {
    case 'FLIGHT_TIMEOUT': return 'It didn\'t land in time. Ask them to throw it again.';
    case 'RECEIVER_LOST': return 'Your phone lost its connection. Ask them to throw it again.';
    case 'THROWER_LOST': return `${them}'s phone lost its connection.`;
    case 'PAYER_STOPPED': return `It couldn't be sent from ${them}'s wallet.`;
    default: return `${them} stopped it.`;
  }
}

/** "Kaleb is throwing you Br 50": slides up wherever you are in the app, and goes away if they give up. */
export function IncomingThrows(): React.JSX.Element {
  const {api, onEvent, hardware, locked} = useApp();
  const t = useTheme();
  const [offer, setOffer] = useState<IncomingThrow | null>(null);

  useEffect(() => {
    const show = (o: IncomingThrow): void => {
      const at = navigationRef.isReady() ? navigationRef.getCurrentRoute()?.name : undefined;
      if (at !== 'Catch' && at !== 'Flick') { // one coin at a time
        hardware.haptics.play('lock');
        setOffer(o);
      }
    };
    return onEvent(e => {
      if (e.event === 'gesture.incoming') {
        show(e.data as unknown as IncomingThrow);
      } else if (e.event === 'gesture.closed') {
        setOffer(o => (o?.session_id === e.data.session_id ? null : o));
      } else if (e.event === 'resync') { // the app was opened because they said "open Bilyon"
        api.incomingGestures().then(r => r.items[0] && show(r.items[0])).catch(() => undefined);
      }
    });
  }, [api, onEvent, hardware]);

  const notNow = (): void => {
    if (offer) {
      void api.declineGesture(offer.session_id).catch(() => undefined);
    }
    setOffer(null);
  };
  return (
    <Sheet visible={!!offer && !locked} onClose={notNow}>
      {offer ? (
        <View style={{alignItems: 'center', gap: 6}} testID="incoming-throw">
          <Avatar name={offer.name} size={64} />
          <Text variant="headline" center style={{marginTop: 8}}>{offer.name} is throwing you</Text>
          <Text variant="money" testID="incoming-amount">{formatMinor(offer.amount, offer.currency)}</Text>
          <View style={{flexDirection: 'row', alignItems: 'center', gap: 6}}>
            <Icon name={offer.verified ? 'shield' : 'user'} size={16} color={offer.verified ? t.c.success : t.c.textMuted} />
            <Text variant="callout" tone={offer.verified ? 'success' : 'muted'}>
              {offer.verified ? 'Checked by ID' : `@${offer.from}`}
            </Text>
          </View>
          <View style={{alignSelf: 'stretch', gap: 8, marginTop: 16}}>
            <Button title="Catch it" testID="catch-it" onPress={() => {
              setOffer(null);
              navigationRef.navigate('Catch', {offer});
            }} />
            <Button title="Not now" kind="ghost" onPress={notNow} />
          </View>
        </View>
      ) : null}
    </Sheet>
  );
}
