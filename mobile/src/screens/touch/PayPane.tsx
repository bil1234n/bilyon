/** Paying: fingerprint, touch, done. Asks more only when the amount or the person calls for it. */
import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {ActivityIndicator, View} from 'react-native';
import {BumpDetector} from '../../gestures/bump';
import {timeLabel} from '../../lib/format';
import {AmountKey, pressKey, toMinor} from '../../lib/amountInput';
import {biometricName} from '../../lib/biometrics';
import {formatMinor, formatShort} from '../../lib/money';
import {fromB64u} from '../../lib/bytes';
import type {OfflineWallet} from '../../offline/wallet';
import {useApp} from '../../state/AppContext';
import {TouchLimits} from '../../touch/limits';
import {ARMED_MS, PayStage, TouchPay} from '../../touch/pay';
import {Offer, qrPayment, readQrOffer} from '../../touch/protocol';
import type {Side} from '../../touch/radio';
import {Avatar, Button, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {AmountDisplay, Keypad} from '../../ui/Keypad';
import {PinPad} from '../../ui/PinPad';
import {QRCode} from '../../ui/QRCode';
import {useTheme} from '../../ui/theme';
import {EdgeBand, motifsFrom} from '../../ui/Weave';
import {errorText} from '../errors';
import {LoadSheet} from './LoadSheet';
import {CoinAt, CoinStage, RunningOut} from './Stage';

export function PayPane({wallet, coin, foot, offerCode, onScan, onDone, bump}: {wallet: OfflineWallet; coin: number;
  /** Room under the buttons (the tab bar's coin sticks out). */ foot: number;
  /** A scanned code, when the phones can't touch. */ offerCode?: string; onScan(): void; onDone(): void; bump(): void}):
  React.JSX.Element {
  const t = useTheme();
  const {hardware, localPin, secure, session, signals} = useApp();
  const [stage, setStage] = useState<PayStage>({at: 'ready'});
  const [side, setSide] = useState<Side>('right');
  const [note, setNote] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const pay = useRef<TouchPay | null>(null);
  const bio = biometricName(signals);
  const {currency} = wallet.limits;
  const available = wallet.available(currency);

  useEffect(() => {
    if (!hardware.radio) {
      return;
    }
    const paidBefore = new Set(wallet.vault.sentTokens().filter(s => s.receipt).map(s => s.payeeId));
    const p = new TouchPay({wallet, radio: hardware.radio, localPin: localPin(),
      limits: new TouchLimits({getItem: k => secure.getItem(`u.${session?.user.id}.${k}`),
        setItem: (k, v) => secure.setItem(`u.${session?.user.id}.${k}`, v),
        removeItem: k => secure.removeItem(`u.${session?.user.id}.${k}`)}),
      known: id => paidBefore.has(id)}, s => {
      setStage(s);
      setNote('note' in s && s.note ? s.note : null);
      const knows = hardware.radio?.side;
      if (s.at === 'meeting' && knows) {
        setSide(knows);
      }
      if (s.at === 'asking' || s.at === 'meeting') {
        hardware.haptics.play('lock');
      } else if (s.at === 'paid') {
        hardware.haptics.play('success');
        bump();
      }
    });
    pay.current = p;
    return () => p.close();
  }, [wallet, hardware, localPin, secure, session, bump]);

  // Feel which side was knocked, so the coin leaves through it.
  const armed = stage.at === 'seeking' || stage.at === 'unconfirmed';
  useEffect(() => {
    if (!armed) {
      return;
    }
    const d = new BumpDetector(setSide);
    const off = hardware.motion.subscribe(s => d.onMotion(s));
    void hardware.motion.start(100).catch(() => undefined);
    return () => {
      off();
      void hardware.motion.stop().catch(() => undefined);
    };
  }, [armed, hardware]);

  const [pinFirst, setPinFirst] = useState(false);
  const [checking, setChecking] = useState(false);
  const byPin = signals?.biometrics === 'none';
  const arm = useCallback(async (pin?: string) => {
    setNote(null);
    if (byPin && pin === undefined) {
      setPinFirst(true);
      return;
    }
    setChecking(true);
    try {
      await pay.current?.arm(undefined, pin);
      setPinFirst(false);
    } catch (e) {
      const code = (e as {code?: string}).code;
      if (code === 'NO_BIOMETRICS') {
        setPinFirst(true);
      } else {
        setNote(code === 'USER_VERIFICATION_FAILED' ? `That ${bio.word} wasn't recognised. Try again.`
          : code === 'PIN' ? (e as Error).message : errorText(e));
      }
    } finally {
      setChecking(false);
    }
  }, [bio.word, byPin]);

  const offer = 'offer' in stage ? stage.offer : null;
  const motifs = useMemo(() => (offer ? motifsFrom(offer.pattern) : null), [offer]);

  if (offerCode) {
    return <QrPay code={offerCode} wallet={wallet} onDone={onDone} bump={bump} />;
  }

  const coinAt: CoinAt = stage.at === 'ready' || stage.at === 'short' ? 'center' : stage.at === 'paid' ? 'gone' : 'edge';
  const empty = available <= 0;
  const confirmWith = byPin ? 'Enter my PIN' : `Confirm with ${bio.word}`;
  const banded = stage.at !== 'ready' && stage.at !== 'short';
  const title = stage.at === 'ready' ? 'Pay by touch'
    : stage.at === 'seeking' ? 'Hold the phones together' : stage.at === 'meeting' ? 'Checking who it is…'
      : stage.at === 'paying' ? 'Paying…' : stage.at === 'unconfirmed' ? 'Touch once more' : '';

  return (
    <View style={{flex: 1}}>
      {stage.at === 'asking' ? (
        <Asking stage={stage} coin={coin} foot={foot} onApprove={o => void pay.current?.approve(o)} onCancel={() => pay.current?.reset()} />
      ) : stage.at === 'paid' ? (
        <Paid stage={stage} side={side} foot={foot} onDone={() => {
          pay.current?.reset();
          onDone();
        }} onAgain={() => pay.current?.reset()} />
      ) : pinFirst && stage.at === 'ready' ? (
        <PinFirst coin={coin} foot={foot} error={note} busy={checking} onPin={pin => void arm(pin)} onCancel={() => {
          setNote(null);
          setPinFirst(false);
        }} />
      ) : (
        <>
          {banded ? <EdgeBand side={side} motifs={motifs} style={bandAt(side)} /> : null}
          <CoinStage side={side} at={coinAt} size={coin} icon={empty ? 'plus' : byPin ? 'lock' : bio.icon}
                     label={stage.at === 'paying' || stage.at === 'unconfirmed' ? formatShort(stage.amount, currency) : undefined}
                     onPress={stage.at === 'ready' ? (empty ? () => setLoading(true) : () => void arm()) : undefined}
                     pressLabel={empty ? 'Load offline money' : confirmWith} />
          <View style={[clearOf(banded ? side : null, foot), {minHeight: 236}]}>
            {stage.at === 'short' ? (
              <>
                <Text variant="title" color={t.c.onHero}>You need {formatShort(stage.missing, currency)} more</Text>
                <Text color={t.c.onHeroMuted}>
                  {stage.offer.payee.name} asked for {formatShort(stage.amount, currency)}. This phone has {formatShort(available, currency)} ready.
                </Text>
                <View style={{flex: 1}} />
                <Button title="Load more" tone="hero" onPress={() => setLoading(true)} />
                <Button title="Cancel" kind="ghost" tone="hero" onPress={() => pay.current?.reset()} />
              </>
            ) : (
              <>
                <Text variant="title" color={t.c.onHero} testID="touch-title">{empty ? 'Load money to start' : title}</Text>
                <Text color={note ? '#FFD9A0' : t.c.onHeroMuted} testID="touch-note">
                  {note ?? (empty ? 'Put some money on this phone. Then you can pay by touching phones, with or without internet.'
                    : stage.at === 'seeking' ? 'Side by side, or back to back. Your payment goes through on its own.'
                      : stage.at === 'ready' ? `${byPin ? 'Enter your PIN' : `Confirm with your ${bio.word}`}, then touch their phone. No internet needed.`
                        : ' ')}
                </Text>
                {stage.at === 'seeking' ? <View style={{marginTop: 10}}><RunningOut until={stage.until} total={ARMED_MS} /></View> : null}
                <View style={{flex: 1}} />
                {stage.at === 'ready' ? (
                  <>
                    <View style={{flexDirection: 'row', alignItems: 'center', marginBottom: 4}}>
                      <Text variant="callout" color={t.c.onHeroMuted} style={{flex: 1}}>
                        On this phone{'  '}
                        <Text variant="subhead" color={t.c.onHero} testID="offline-available">{formatMinor(available, currency)}</Text>
                      </Text>
                      {empty ? null : <Text variant="callout" color={t.c.primary} onPress={() => setLoading(true)}>Load more</Text>}
                    </View>
                    <Button title={empty ? 'Load offline money' : confirmWith} tone="hero"
                            onPress={empty ? () => setLoading(true) : () => void arm()} testID="touch-arm" />
                    <Button title="Scan their code instead" kind="ghost" tone="hero" onPress={onScan} />
                  </>
                ) : (
                  <Button title={stage.at === 'unconfirmed' ? 'Finish later' : 'Cancel'} kind="ghost" tone="hero"
                          onPress={() => pay.current?.reset()} />
                )}
              </>
            )}
          </View>
        </>
      )}
      <LoadSheet wallet={wallet} visible={loading} atLeast={stage.at === 'short' ? stage.missing : 0}
                 key={stage.at === 'short' ? 'short' : 'load'} onClose={() => setLoading(false)} onLoaded={() => {
          setLoading(false);
          bump();
          if (stage.at === 'short') {
            pay.current?.reset();
            setNote('Loaded. Confirm, then touch their phone again.');
          }
        }} />
    </View>
  );
}

export const BAND = 46;

export function bandAt(side: Side): object {
  return {position: 'absolute', ...(side === 'left' || side === 'right' ? {top: 0, bottom: 0, [side]: 0}
    : {left: 0, right: 0, [side]: 0})};
}

/** Keeps words and buttons off the woven band. */
export function clearOf(side: Side | null, foot: number): object {
  const at = (s: Side, n: number): number => (side === s ? n + BAND : n);
  return {paddingLeft: at('left', 24), paddingRight: at('right', 24), paddingBottom: at('bottom', foot), gap: 8};
}

/** No fingerprint sensor on this phone, or nobody's finger on it: the PIN comes first, then the touch. */
function PinFirst({coin, foot, error, busy, onPin, onCancel}: {coin: number; foot: number; error: string | null; busy: boolean;
  onPin(pin: string): void; onCancel(): void}): React.JSX.Element {
  const t = useTheme();
  return (
    <View style={{flex: 1, justifyContent: 'flex-end'}} testID="pin-first">
      <View style={{backgroundColor: t.c.elevated, borderTopLeftRadius: t.radius.sheet, borderTopRightRadius: t.radius.sheet,
        paddingHorizontal: 22, paddingTop: 22, paddingBottom: foot, minHeight: coin}}>
        <Text variant="headline" center>Enter your PIN</Text>
        <Text variant="callout" tone="muted" center style={{marginTop: 4, marginBottom: 14}}>Then touch their phone within a minute.</Text>
        <PinPad compact busy={busy} error={error} onComplete={onPin} />
        <Button title="Cancel" kind="ghost" size="md" style={{marginTop: 10}} onPress={onCancel} />
      </View>
    </View>
  );
}

/** Who and how much, big enough to check at a glance. Only shown when the rules want a second look. */
function Asking({stage, coin, foot, onApprove, onCancel}: {stage: Extract<PayStage, {at: 'asking'}>; coin: number; foot: number;
  onApprove(o: {amount?: number; pin?: string}): void; onCancel(): void}): React.JSX.Element {
  const t = useTheme();
  const {offer, need, note} = stage;
  const [text, setText] = useState('0');
  const typed = toMinor(text, offer.currency);
  const amount = offer.amount ?? typed;
  const pinStep = need.pin && amount > 0;
  return (
    <View style={{flex: 1}}>
      <View style={{flex: 1, justifyContent: 'flex-end', paddingLeft: 24, paddingRight: 64, paddingBottom: 18, gap: 4}}>
        <EdgeBand side="right" width={40} motifs={motifsFrom(offer.pattern)} style={bandAt('right')} />
        <Payee offer={offer} />
      </View>
      <View style={{backgroundColor: t.c.elevated, borderTopLeftRadius: t.radius.sheet, borderTopRightRadius: t.radius.sheet,
        paddingHorizontal: 22, paddingTop: 20, paddingBottom: foot, minHeight: coin}}>
        {offer.amount === null && !pinStep ? (
          <>
            <AmountDisplay value={text} currency={offer.currency} caption={note ?? 'They left the amount to you'} />
            <Keypad currency={offer.currency} onKey={(k: AmountKey) => setText(v => pressKey(v, k, offer.currency))} height={52} />
          </>
        ) : (
          <View style={{alignItems: 'center', paddingBottom: 14}}>
            <Text variant="money" testID="ask-amount">{formatMinor(amount, offer.currency)}</Text>
            {offer.reference ? <Text variant="callout" tone="muted">{offer.reference}</Text> : null}
          </View>
        )}
        {pinStep ? (
          <>
            <Text variant="callout" tone="muted" center style={{marginBottom: 8}}>Enter your PIN to pay this much</Text>
            <PinPad compact error={note ?? null} onComplete={pin => onApprove({amount, pin})} />
          </>
        ) : (
          <View style={{gap: 10, marginTop: 8}}>
            <Button title={amount ? `Pay ${formatShort(amount, offer.currency)}` : 'Enter an amount'} disabled={!amount}
                    testID="touch-approve" onPress={() => onApprove({amount})} />
          </View>
        )}
        <Button title="Don't pay" kind="ghost" size="md" style={{marginTop: 10}} onPress={onCancel} />
      </View>
    </View>
  );
}

function Payee({offer}: {offer: Offer}): React.JSX.Element {
  const t = useTheme();
  const {payee} = offer;
  return (
    <>
      <Avatar name={payee.name} size={56} />
      <Text variant="title" color={t.c.onHero} style={{marginTop: 10}} testID="payee-name">{payee.name}</Text>
      <View style={{flexDirection: 'row', alignItems: 'center', gap: 6}}>
        <Icon name={payee.verified ? 'shield' : 'alert'} size={17} color={payee.verified ? '#7FE0B2' : '#FFD9A0'} />
        <Text variant="callout" color={payee.verified ? '#7FE0B2' : '#FFD9A0'}>
          {payee.verified ? (payee.kind === 'business' ? 'Checked business' : 'Checked by ID') : 'Name not checked by us yet'}
        </Text>
      </View>
    </>
  );
}

function Paid({stage, side, foot, onDone, onAgain}: {stage: Extract<PayStage, {at: 'paid'}>; side: Side; foot: number;
  onDone(): void; onAgain(): void}): React.JSX.Element {
  const t = useTheme();
  const {liveStatus} = useApp();
  const at = new Date(stage.receipt.at * 1000);
  return (
    <View style={[{flex: 1}, clearOf(side, foot)]} testID="touch-paid">
      <EdgeBand side={side} motifs={motifsFrom(stage.offer.pattern)} style={bandAt(side)} />
      <View style={{flex: 1, justifyContent: 'center', gap: 6}}>
        <View style={{width: 58, height: 58, borderRadius: 29, backgroundColor: t.c.primary, alignItems: 'center',
          justifyContent: 'center', marginBottom: 12}}>
          <Icon name="check" size={32} color={t.c.onPrimary} strokeWidth={2.8} />
        </View>
        <Text variant="headline" color={t.c.onHeroMuted}>Paid</Text>
        <Text variant="money" color={t.c.onHero} testID="paid-amount">{formatMinor(stage.amount, stage.offer.currency)}</Text>
        <Text variant="headline" color={t.c.onHero}>to {stage.offer.payee.name}</Text>
        <Text color={t.c.onHeroMuted} style={{marginTop: 6}}>
          {timeLabel(at.toISOString())}. Their phone signed a receipt.
          {liveStatus === 'open' ? '' : ' The payment settles by itself when either of you is back online.'}
        </Text>
      </View>
      <View style={{gap: 10}}>
        <Button title="Done" tone="hero" onPress={onDone} />
        <Button title="Pay someone else" kind="ghost" tone="hero" onPress={onAgain} />
      </View>
    </View>
  );
}

/** No radio in common: they show a code, you confirm, you show a code back. The same checks as a touch. */
function QrPay({code, wallet, onDone, bump}: {code: string; wallet: OfflineWallet; onDone(): void; bump(): void}):
  React.JSX.Element {
  const t = useTheme();
  const {signals, localPin} = useApp();
  const bio = biometricName(signals);
  const byPin = signals?.biometrics === 'none';
  const [amountText, setAmountText] = useState('0');
  const [shown, setShown] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [askPin, setAskPin] = useState(false);
  const person = wallet.cards.find(c => c.kind === 'person');
  const card = person ? fromB64u(person.card) : null;
  const read = useMemo(() => {
    try {
      return {offer: readQrOffer(code, {server: wallet.server, blocked: wallet.blocked, now: wallet.now,
        me: {ids: wallet.cards.filter(c => c.own).map(c => c.id), card: null}}), problem: null};
    } catch (e) {
      return {offer: null, problem: errorText(e)};
    }
  }, [code, wallet]);

  if (!read.offer) {
    return (
      <View style={{flex: 1, padding: 24, justifyContent: 'center', gap: 16}}>
        <Icon name="alert" size={40} color={t.c.primary} />
        <Text variant="title" color={t.c.onHero}>Can't pay this code</Text>
        <Text color={t.c.onHeroMuted}>{read.problem}</Text>
        <Button title="Back" tone="hero" onPress={onDone} />
      </View>
    );
  }
  const {offer} = read;
  const amount = offer.amount ?? toMinor(amountText, offer.currency);

  async function sign(pin?: string): Promise<void> {
    if (!read.offer) {
      return;
    }
    if ((amount > 500_00 || byPin) && !pin) {
      setAskPin(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (pin) {
        const r = await localPin()?.check(pin);
        if (r !== 'ok') {
          throw new Error(typeof r === 'object' ? `Wrong PIN. ${r.left} tries left.` : 'Sign in with internet, then try again.');
        }
      }
      const bundle = await wallet.vault.mint(offer.payee.id, amount, offer.currency, {session: offer.sessionId,
        orderId: offer.orderId, note: `Pay ${formatMinor(amount, offer.currency)} to ${offer.payee.name}`});
      setShown(qrPayment(bundle, card));
      bump();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
      setAskPin(false);
    }
  }

  return shown ? (
    <View style={{flex: 1, padding: 24, alignItems: 'center', justifyContent: 'center', gap: 16}}>
      <Text variant="title" color={t.c.onHero} center>Let {offer.payee.name} scan this</Text>
      <View style={{backgroundColor: '#FFFFFF', borderRadius: 20, padding: 10}}><QRCode value={shown} size={300} /></View>
      <Text color={t.c.onHeroMuted} center>
        It's {formatMinor(amount, offer.currency)}, made out to them. Nobody else can use this code, and it only counts once.
      </Text>
      <Button title="They've got it" tone="hero" style={{alignSelf: 'stretch'}} onPress={onDone} />
    </View>
  ) : (
    <View style={{flex: 1, justifyContent: 'flex-end'}}>
      <View style={{paddingHorizontal: 24, paddingBottom: 18}}><Payee offer={offer} /></View>
      <View style={{backgroundColor: t.c.elevated, borderTopLeftRadius: t.radius.sheet, borderTopRightRadius: t.radius.sheet,
        padding: 22, gap: 10}}>
        {offer.amount === null && !askPin ? (
          <>
            <AmountDisplay value={amountText} currency={offer.currency} caption="They left the amount to you" />
            <Keypad currency={offer.currency} onKey={k => setAmountText(v => pressKey(v, k, offer.currency))} height={52} />
          </>
        ) : <Text variant="money" center>{formatMinor(amount, offer.currency)}</Text>}
        {error ? <Text variant="callout" tone="danger" center>{error}</Text> : null}
        {askPin ? <PinPad compact busy={busy} onComplete={pin => void sign(pin)} /> : busy ? <ActivityIndicator color={t.c.accent} /> : (
          <Button title={byPin ? 'Enter my PIN' : `Confirm with ${bio.word}`} disabled={!amount} onPress={() => void sign()} />
        )}
        <Button title="Don't pay" kind="ghost" size="md" onPress={onDone} />
      </View>
    </View>
  );
}
