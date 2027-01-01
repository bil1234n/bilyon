/** My permission to pay on other people's phones: a separate PIN, my limits, my face, and an undo for each payment. */
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {Linking, View} from 'react-native';
import type {GuestPaySettings} from '../../api/client';
import {relativeTime} from '../../lib/format';
import {formatMinor, formatShort} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {Avatar, Banner, Button, Card, Chip, Divider, ListItem, Row, Screen, Section, Sheet, SkeletonList, Text}
  from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {PinPad, PinPadHandle} from '../../ui/PinPad';
import {useTheme} from '../../ui/theme';
import {useToast} from '../../ui/Toast';
import {weakPinReason} from '../auth/CreatePinScreen';
import {errorText} from '../errors';

const PER_PAYMENT = [100_00, 300_00, 500_00, 1_000_00];

export function GuestPayScreen({navigation}: MainScreenProps<'GuestPay'>): React.JSX.Element {
  const t = useTheme();
  const toast = useToast();
  const confirm = useConfirm();
  const {api, me, refresh, onEvent} = useApp();
  const [s, setS] = useState<GuestPaySettings | null>(null);
  const [limit, setLimit] = useState(500_00);
  const [setup, setSetup] = useState(false);
  const [first, setFirst] = useState<string | null>(null);
  const [pinError, setPinError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pad = useRef<PinPadHandle>(null);

  const load = useCallback(async () => {
    try {
      const got = await api.guestPay();
      setS(got);
      setLimit(got.per_payment);
    } catch (e) {
      toast({tone: 'danger', title: errorText(e)});
    }
  }, [api, toast]);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'security.event' || e.event === 'payment.updated') {
      void load(); // it was just used on another phone
    }
  }), [onEvent, load]);

  async function attempt(fn: () => Promise<unknown>, done?: string): Promise<void> {
    setBusy(true);
    try {
      await fn();
      if (done) {
        toast({tone: 'success', title: done});
      }
      await load();
    } catch (e) {
      if ((e as {code?: string}).code !== 'CONFIRM_CANCELLED') {
        toast({tone: 'danger', title: errorText(e)});
      }
    } finally {
      setBusy(false);
    }
  }

  function typed(pin: string): void {
    if (first === null) {
      const weak = weakPinReason(pin, me?.user.phone ?? '');
      if (weak) {
        setPinError(weak);
        return;
      }
      setPinError(null);
      setFirst(pin);
      pad.current?.clear();
      return;
    }
    if (pin !== first) {
      setFirst(null);
      setPinError('Those two didn\'t match. Start again.');
      return;
    }
    setSetup(false);
    setFirst(null);
    const body = {pin, per_payment: limit, per_day: Math.min(limit * 2, s?.max_per_day ?? limit * 2)};
    // A short pause lets this sheet close before the confirmation opens.
    setTimeout(() => void attempt(() => api.withStepUp(confirm({title: 'Pay on other phones'}), tok => api.guestPayOn(body, tok)),
      'You can now pay on other phones'), 350);
  }

  if (!s) {
    return <Screen title="Pay on another phone" onBack={() => navigation.goBack()}><SkeletonList rows={4} /></Screen>;
  }
  const day = Math.min(limit * 2, s.max_per_day);
  return (
    <Screen title="Pay on another phone" onBack={() => navigation.goBack()} footer={s.enabled && !s.locked ? undefined : (
      <Button title={s.locked ? 'Set a new PIN' : 'Turn on'} loading={busy} onPress={() => setSetup(true)} testID="guest-on" />
    )}>
      <Text tone="muted" style={{marginBottom: 18}}>
        Phone off, lost or at home? You can still pay on a shop's phone, or a friend's. Type your number, show your face or
        a code we text you, and enter a PIN that works for nothing else.
      </Text>
      {s.locked ? <Banner tone="warning" icon="lock" title="Locked after three wrong PINs"
                          message="Your wallet PIN still works. Set a new PIN for other phones to use this again." /> : null}
      <Card padded={false} style={{paddingHorizontal: 16}}>
        {[['shield', 'Only shops we\'ve checked', 'Nobody can send themselves your money this way'],
          ['lock', 'A PIN of its own', 'Your wallet PIN never touches another phone'],
          ['bell', 'You hear about every payment', 'By SMS, with a way to undo it']].map(([icon, title, sub], i) => (
          <View key={title}>
            {i ? <Divider inset={56} /> : null}
            <ListItem title={title as string} subtitle={sub} left={<Avatar name={title as string} icon={icon as 'shield'} />} />
          </View>
        ))}
      </Card>
      <Section title="Most you can pay at once">
        <Row gap={8} wrap>
          {PER_PAYMENT.filter(v => v <= s.max_per_payment).map(v => (
            <Chip key={v} label={formatShort(v, s.currency)} active={v === limit} onPress={() => setLimit(v)} />
          ))}
        </Row>
        <Text variant="caption" tone="muted" style={{marginTop: 10}}>And up to {formatShort(day, s.currency)} in a day.</Text>
        {s.enabled && limit !== s.per_payment ? (
          <Button title="Save with a new PIN" kind="secondary" size="md" style={{marginTop: 12}} onPress={() => setSetup(true)} />
        ) : null}
      </Section>
      {s.enabled ? (
        <>
          <Section title="Your face">
            <Card>
              <Row gap={14}>
                <Icon name="face" size={34} color={s.face ? t.c.success : t.c.textMuted} />
                <View style={{flex: 1}}>
                  <Text variant="subhead">{s.face ? 'Linked' : 'Not linked'}</Text>
                  <Text variant="caption" tone="muted">{s.face_available
                    ? 'The national ID service checks it. We never get your picture, only a yes.' : 'Not available yet. We text you a code instead.'}</Text>
                </View>
                {s.face_available && !s.face ? <Button title="Link" size="md" loading={busy} testID="link-face" onPress={() => void attempt(async () => {
                  const c = await api.withStepUp(confirm({title: 'Link your face'}), tok => api.guestPayLinkFace(tok));
                  if (c.url) {
                    await Linking.openURL(c.url);
                  } else {
                    await api.simulatedFace(c.id, `face:${me?.user.phone ?? ''}`);
                  }
                })} /> : null}
              </Row>
            </Card>
          </Section>
          <Section title="Paid on other phones">
            {s.recent?.length ? (
              <Card padded={false} style={{paddingHorizontal: 16}}>
                {s.recent.map((r, i) => (
                  <View key={r.id}>
                    {i ? <Divider inset={56} /> : null}
                    <ListItem title={r.merchant} subtitle={`${relativeTime(r.paid_at)}, ${r.ref_id}`} left={<Avatar name={r.merchant} />}
                              right={(
                                <View style={{alignItems: 'flex-end'}}>
                                  <Text variant="subhead">{formatMinor(r.amount, r.currency)}</Text>
                                  <Text variant="caption" tone="danger" onPress={() => void attempt(() => api.guestPayNotMe(r.id),
                                    'Switched off. We\'re getting your money back.')}>That wasn't me</Text>
                                </View>
                              )} />
                  </View>
                ))}
              </Card>
            ) : <Text tone="muted">Nothing yet.</Text>}
          </Section>
          <Button title="Turn off" kind="danger" style={{marginTop: 28}} loading={busy}
                  onPress={() => void attempt(() => api.guestPayOff().then(() => refresh()), 'Turned off')} />
        </>
      ) : null}
      <Sheet visible={setup} onClose={() => {
        setSetup(false);
        setFirst(null);
        setPinError(null);
      }} title={first ? 'Type it once more' : 'Choose a PIN for other phones'}>
        <Text variant="callout" tone="muted" style={{marginBottom: 14}}>Not the one you open Bilyon with.</Text>
        <PinPad ref={pad} compact error={pinError} onComplete={typed} />
      </Sheet>
    </Screen>
  );
}
