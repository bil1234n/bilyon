/** Getting paid: say how much, hold the phones together, and the screen turns yellow when the money is really here. */
import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {Pressable, View} from 'react-native';
import type {IdentityCard} from '../../api/client';
import {BumpDetector} from '../../gestures/bump';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {formatMinor, formatShort} from '../../lib/money';
import {paidSentence} from '../../lib/speech';
import type {OfflineWallet} from '../../offline/wallet';
import {useApp} from '../../state/AppContext';
import {CollectStage, TouchCollect} from '../../touch/collect';
import type {PayeeRequest} from '../../touch/protocol';
import type {Side} from '../../touch/radio';
import {Avatar, Button, Sheet, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {QRCode} from '../../ui/QRCode';
import {Scanner} from '../../ui/Scanner';
import {useTheme} from '../../ui/theme';
import {EdgeBand, motifsFrom, PatternStrip} from '../../ui/Weave';
import {errorText} from '../errors';
import {bandAt, clearOf} from './PayPane';
import {CoinStage, CROSSING_MS, Flood} from './Stage';

export type SpeakPreference = 'off' | 'en' | 'am';
export const SPEAK_KEY = 'bilyon.speak';

export interface CollectPreset {
  cardId?: string;
  amount?: number;
  orderId?: string;
  reference?: string;
}

export function CollectPane({wallet, coin, foot, preset, onDone, bump, onYellow, above}: {wallet: OfflineWallet; coin: number;
  /** Room under the buttons (the tab bar's coin sticks out). */ foot: number;
  preset?: CollectPreset; onDone(): void; bump(): void; /** The yellow has covered this pane. */ onYellow(on: boolean): void;
  /** Height of what's above this pane, so the yellow can cover that too. */ above: number}): React.JSX.Element {
  const t = useTheme();
  const {hardware, kv, deviceSigner, liveStatus} = useApp();
  const {currency, per_payment: most} = wallet.limits;
  const cards = wallet.cards;
  const [cardId, setCardId] = useState(preset?.cardId ?? cards[0]?.id ?? '');
  const card = cards.find(c => c.id === cardId) ?? cards[0];
  const [text, setText] = useState('0');
  const [stage, setStage] = useState<CollectStage>({at: 'idle'});
  const [side, setSide] = useState<Side>('left');
  const [error, setError] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [code, setCode] = useState<string | null>(null);
  const [scanning, setScanning] = useState(false);
  const [coinY, setCoinY] = useState(200);
  const collect = useRef<TouchCollect | null>(null);
  const typed = toMinor(text, currency);
  const tooMuch = typed > most;

  const say = useCallback(async (amount: number, ccy: string) => {
    const lang = ((await kv.getItem(SPEAK_KEY)) ?? 'en') as SpeakPreference;
    if (lang !== 'off' && hardware.voice) {
      const spoken = await hardware.voice.speak(paidSentence(amount, ccy, lang), lang).catch(() => false);
      if (!spoken && lang === 'am') { // no Amharic voice on this phone
        await hardware.voice.speak(paidSentence(amount, ccy, 'en'), 'en').catch(() => false);
      }
    }
  }, [hardware, kv]);

  useEffect(() => {
    let alive = true;
    let c: TouchCollect | null = null;
    void deviceSigner().then(signer => {
        if (!alive) {
          return;
        }
        c = new TouchCollect({wallet, radio: hardware.radio, signer}, s => {
          setStage(s);
          const knows = hardware.radio?.side;
          if (s.at === 'connected') {
            hardware.haptics.play('lock');
            if (knows) {
              setSide(knows);
            }
          } else if (s.at === 'received') {
            setTimeout(() => hardware.haptics.play('success'), CROSSING_MS);
            if (!s.taken.again) {
              setTimeout(() => void say(s.taken.amount, s.taken.currency), CROSSING_MS + 500);
            }
            bump();
          }
        });
        collect.current = c;
        if (preset?.amount && card) {
          void start({amount: preset.amount, currency, orderId: preset.orderId, reference: preset.reference});
        }
      });
    return () => {
      alive = false;
      c?.close();
    };
    // The preset is what the till asked for when this screen opened.
  }, [wallet, hardware, deviceSigner]); // eslint-disable-line react-hooks/exhaustive-deps

  const waiting = stage.at === 'waiting' || stage.at === 'connected';
  useEffect(() => {
    if (!waiting) {
      return;
    }
    const d = new BumpDetector(setSide);
    const off = hardware.motion.subscribe(s => d.onMotion(s));
    void hardware.motion.start(100).catch(() => undefined);
    return () => {
      off();
      void hardware.motion.stop().catch(() => undefined);
    };
  }, [waiting, hardware]);

  async function start(request: PayeeRequest): Promise<void> {
    if (!card || !collect.current) {
      return;
    }
    setError(null);
    setCode(null);
    try {
      await collect.current.start(card, request);
      if (!hardware.radio) {
        setCode(await collect.current.offerCode(card, request));
      }
    } catch (e) {
      setError(errorText(e));
    }
  }

  const motifs = useMemo(() => (stage.at === 'connected' || stage.at === 'received') && stage.pattern
    ? motifsFrom(stage.pattern) : null, [stage]);

  if (!card) {
    return (
      <View style={{flex: 1, padding: 24, justifyContent: 'center', gap: 10}}>
        <Text variant="title" color={t.c.onHero}>Connect once to get ready</Text>
        <Text color={t.c.onHeroMuted}>Open Bilyon with internet on this phone once. After that you can be paid without it.</Text>
      </View>
    );
  }

  if (stage.at === 'idle') {
    return (
      <View style={{flex: 1, paddingHorizontal: 20, paddingBottom: foot}}>
        <View style={{flex: 1, justifyContent: 'center', gap: 4}}>
          <Pressable disabled={cards.length < 2} onPress={() => setChoosing(true)} accessibilityRole="button" testID="collect-as"
                     accessibilityLabel={`Paid to ${card.name}${cards.length > 1 ? ', change' : ''}`}
                     style={{alignSelf: 'center', flexDirection: 'row', alignItems: 'center', gap: 9, height: 44,
                       paddingLeft: 6, paddingRight: 14, borderRadius: 22, backgroundColor: t.c.heroRaised}}>
            <Avatar name={card.name} size={32} />
            <Text variant="callout" color={t.c.onHero}>{card.kind === 'business' ? card.name : 'My wallet'}</Text>
            {cards.length > 1 ? <Icon name="chevronDown" size={18} color={t.c.onHeroMuted} /> : null}
          </Pressable>
          <AmountDisplay value={text} currency={currency} tone="hero" />
          <Text variant="callout" center color={error || tooMuch ? '#FFB3A4' : t.c.onHeroMuted}>
            {error ?? (tooMuch ? `One touch can take up to ${formatShort(most, currency)}.`
              : typed ? ' ' : 'Leave it at zero to let them choose.')}
          </Text>
        </View>
        <Keypad currency={currency} tone="hero" onKey={(k: AmountKey) => setText(v => pressKey(v, k, currency))} />
        <Button title={typed ? `Get paid ${formatShort(typed, currency)}` : 'Get paid any amount'} tone="hero" disabled={tooMuch}
                style={{marginTop: 12}} testID="collect-start" onPress={() => void start({amount: typed || null, currency})} />
        <Sheet visible={choosing} onClose={() => setChoosing(false)} title="Who gets the money?">
          {cards.map(c => (
            <Choice key={c.id} card={c} on={c.id === card.id} onPress={() => {
              setCardId(c.id);
              setChoosing(false);
            }} />
          ))}
        </Sheet>
      </View>
    );
  }

  const {request} = stage;
  const received = stage.at === 'received' ? stage : null;
  const again = (): void => {
    onYellow(false);
    collect.current?.stop();
    setCode(null);
    setText('0');
  };

  return (
    <View style={{flex: 1}}>
      {code ? (
        <View style={{flex: 1, alignItems: 'center', justifyContent: 'center', gap: 14, padding: 24}}>
          <Text variant="title" color={t.c.onHero} center>
            {request.amount ? formatMinor(request.amount, currency) : 'Any amount'}
          </Text>
          <View style={{backgroundColor: '#FFFFFF', borderRadius: 20, padding: 10}}><QRCode value={code} size={270} /></View>
          <Text color={t.c.onHeroMuted} center>
            They scan this in Bilyon and confirm. Then you scan the code on their phone.
          </Text>
        </View>
      ) : (
        <>
        <EdgeBand side={side} motifs={motifs} style={bandAt(side)} />
        <CoinStage onCenter={setCoinY} side={side} at={received ? 'center' : 'gone'} size={coin} slot={!received} delay={received ? CROSSING_MS * 0.7 : 0}
                   label={received ? formatShort(received.taken.amount, currency) : undefined} />
        </>
      )}
      <View style={[clearOf(code ? null : side, foot), {minHeight: 210}]}>
        {code ? (
          <>
            <View style={{flex: 1}} />
            <Button title="Scan their code" tone="hero" onPress={() => setScanning(true)} />
          </>
        ) : (
          <>
            <Text variant="money" color={t.c.onHero} testID="collect-amount">
              {request.amount ? formatMinor(request.amount, currency) : 'Any amount'}
            </Text>
            <Text variant="headline" color={t.c.onHero}>{stage.at === 'connected' ? 'They\'re paying…' : 'Hold the phones together'}</Text>
            <Text color={stage.at === 'waiting' && stage.note ? '#FFD9A0' : t.c.onHeroMuted} testID="touch-note">
              {stage.at === 'waiting' && stage.note ? stage.note
                : `Paid to ${card.name}. Check that both phones show the same pattern.`}
            </Text>
            <View style={{flex: 1}} />
            <Button title="Use QR codes instead" kind="ghost" tone="hero" onPress={() => {
              collect.current?.offerCode(card, request).then(setCode).catch(e => setError(errorText(e)));
            }} />
          </>
        )}
        <Button title="Cancel" kind="ghost" tone="hero" onPress={again} />
      </View>
      <View pointerEvents="box-none" style={{position: 'absolute', left: 0, right: 0, bottom: 0, top: -above}}>
      <Flood on={!!received} delay={code ? 0 : CROSSING_MS + 300} origin={coinY + above} onFull={() => onYellow(true)}>
        {received ? (
          <View style={{flex: 1, padding: 24, paddingTop: above, paddingBottom: foot}} testID="touch-received">
            <View style={{flex: 1, justifyContent: 'center', gap: 4}}>
              <Icon name="check" size={54} color={t.c.onPrimary} strokeWidth={2.6} />
              <Text variant="headline" color={t.c.onPrimary} style={{marginTop: 10}}>
                {received.taken.again ? 'You already have this payment' : 'You got'}
              </Text>
              <Text variant="money" color={t.c.onPrimary} testID="received-amount" style={{fontSize: 52, lineHeight: 62}}>
                {formatMinor(received.taken.amount, received.taken.currency)}
              </Text>
              <Text variant="headline" color={t.c.onPrimary}>
                {received.taken.payer ? `from ${received.taken.payer.name}` : 'from a Bilyon wallet'}
              </Text>
              <Text color={t.c.onPrimary} style={{marginTop: 8, opacity: 0.85}}>
                {liveStatus === 'open' ? `It's being added to ${card.kind === 'business' ? 'the shop\'s balance' : 'your wallet'} now.`
                  : `It's safe on this phone and reaches ${card.kind === 'business' ? 'the shop\'s balance' : 'your wallet'} when you're back online.`}
              </Text>
              {motifs ? <View style={{marginTop: 18}}><PatternStrip motifs={motifs} /></View> : null}
            </View>
            <Pressable onPress={preset?.amount ? onDone : again} accessibilityRole="button" testID="collect-next"
                       style={({pressed}) => ({height: 56, borderRadius: 28, alignItems: 'center', justifyContent: 'center',
                         backgroundColor: pressed ? '#1D4033' : t.c.onPrimary})}>
              <Text variant="subhead" color="#FFFFFF">{preset?.amount ? 'Done' : 'Next payment'}</Text>
            </Pressable>
          </View>
        ) : null}
      </Flood>
      </View>
      <Sheet visible={scanning} onClose={() => setScanning(false)} title="Scan their code">
        <Scanner height={300} onCode={v => {
          collect.current?.scanned(card, request, v).then(() => setScanning(false))
            .catch(e => setError(errorText(e)));
          return v.startsWith('bilyon-offline:p:');
        }} />
        {error ? <Text variant="callout" tone="danger" center style={{marginTop: 12}}>{error}</Text> : null}
      </Sheet>
    </View>
  );
}

function Choice({card, on, onPress}: {card: IdentityCard; on: boolean; onPress(): void}): React.JSX.Element {
  const t = useTheme();
  return (
    <View style={{flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 10}}>
      <Avatar name={card.name} />
      <View style={{flex: 1}}>
        <Text variant="subhead" onPress={onPress}>{card.name}</Text>
        <Text variant="caption" tone="muted">{card.kind === 'business' ? 'Shop balance' : 'Your own wallet'}</Text>
      </View>
      {on ? <Icon name="check" color={t.c.accent} /> : <Button title="Choose" kind="secondary" size="md" onPress={onPress} />}
    </View>
  );
}
