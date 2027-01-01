import React, {useCallback, useEffect, useState} from 'react';
import {View} from 'react-native';
import type {AuthSessionItem, Passkey, SecurityEventItem, TrustedDeviceItem} from '../../api/client';
import {formatPhone} from '../../auth/deviceStore';
import {biometricName} from '../../lib/biometrics';
import {relativeTime} from '../../lib/format';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useConfirm} from '../../state/ConfirmContext';
import {useAsk} from '../../ui/Ask';
import {Avatar, Banner, Button, Card, Divider, EmptyState, ListItem, Pill, Screen, Section, Sheet, SkeletonList, Text,
  Toggle} from '../../ui/components';
import {IconName} from '../../ui/Icon';
import {PinPad} from '../../ui/PinPad';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

const EVENT: Record<string, {label: string; icon: IconName; alert?: boolean}> = {
  REGISTERED: {label: 'Account created', icon: 'sparkle'},
  LOGIN: {label: 'Signed in', icon: 'key'},
  STEP_UP: {label: 'Payment confirmed', icon: 'shield'},
  PIN_SET: {label: 'PIN created', icon: 'lock'},
  PIN_CHANGED: {label: 'PIN changed', icon: 'lock'},
  PIN_RESET: {label: 'PIN reset by SMS', icon: 'lock', alert: true},
  PIN_FAILED: {label: 'Wrong PIN entered', icon: 'alert'},
  PIN_LOCKED: {label: 'PIN locked after too many tries', icon: 'alert', alert: true},
  PHONE_LINKED: {label: 'Phone number added', icon: 'phone'},
  DEVICE_TRUSTED: {label: 'New phone signed in', icon: 'phone', alert: true},
  DEVICE_UNTRUSTED: {label: 'Phone removed', icon: 'phone', alert: true},
  SESSION_REVOKED: {label: 'Signed out', icon: 'logout'},
  PROFILE_UPDATED: {label: 'Profile updated', icon: 'user'},
  PASSKEY_REMOVED: {label: 'Passkey removed', icon: 'key', alert: true},
  DEVICE_REGISTERED: {label: 'Offline payments set up', icon: 'offline'},
  DEVICE_REVOKED: {label: 'Offline payments turned off for a phone', icon: 'phone', alert: true},
  DEVICE_FROZEN: {label: 'Phone blocked after a suspicious offline payment', icon: 'alert', alert: true},
  BIOMETRICS_ON: {label: 'Fingerprint or face turned on', icon: 'fingerprint'},
  BIOMETRICS_OFF: {label: 'Fingerprint or face turned off', icon: 'fingerprint'},
  ACCOUNT_FROZEN: {label: 'Wallet frozen', icon: 'lock', alert: true},
  ACCOUNT_UNFROZEN: {label: 'Wallet unfrozen', icon: 'lock'},
  OFFLINE_LOADED: {label: 'Offline money loaded', icon: 'offline'},
  GUEST_PAY_ON: {label: 'Paying on another phone turned on', icon: 'store'},
  GUEST_PAY_OFF: {label: 'Paying on another phone turned off', icon: 'store'},
  GUEST_PAY_USED: {label: 'Paid on a seller\'s phone', icon: 'store'},
  WEB_LOGIN_APPROVED: {label: 'Signed in on a computer', icon: 'globe', alert: true},
  TWO_FACTOR_ON: {label: 'Two-step sign-in turned on', icon: 'shield'},
  TWO_FACTOR_OFF: {label: 'Two-step sign-in turned off', icon: 'shield', alert: true},
};

export function SecurityScreen({navigation}: MainScreenProps<'Security'>): React.JSX.Element {
  const toast = useToast();
  const ask = useAsk();
  const confirm = useConfirm();
  const {api, onEvent, me, refresh, signOut, pinDevice, signals, setBiometrics} = useApp();
  const [keys, setKeys] = useState<Passkey[] | null>(null);
  const [events, setEvents] = useState<SecurityEventItem[] | null>(null);
  const [phones, setPhones] = useState<TrustedDeviceItem[]>([]);
  const [sessions, setSessions] = useState<AuthSessionItem[]>([]);
  const [askPin, setAskPin] = useState(false);
  const [freezing, setFreezing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [pinError, setPinError] = useState<string | null>(null);
  const hasPin = !!me?.user.has_pin;
  const bio = biometricName(signals);
  const frozen = !!me?.user.frozen;

  const load = useCallback(async () => {
    try {
      const [k, e, d, s] = await Promise.all([api.passkeysList(), api.securityEvents(), api.trustedDevices(),
        api.sessions()]);
      setKeys(k.items);
      setEvents(e.items);
      setPhones(d.items);
      setSessions(s.items);
    } catch (err) {
      toast({tone: 'danger', title: 'Couldn\'t load security', message: errorText(err)});
    }
  }, [api, toast]);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'security.event') {
      void load();
    }
  }), [onEvent, load]);

  const attempt = async (fn: () => Promise<unknown>, done?: string): Promise<void> => {
    setBusy(true);
    try {
      await fn();
      if (done) {
        toast({tone: 'success', title: done});
      }
      await refresh();
      await load();
    } catch (e) {
      if ((e as {code?: string}).code !== 'CONFIRM_CANCELLED') {
        toast({tone: 'danger', title: errorText(e)});
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen title="Security" onBack={() => navigation.goBack()}>
      {frozen ? (
        <View style={{marginBottom: 6}}>
          <Banner tone="danger" icon="lock" title="Your wallet is frozen"
                  message={me?.user.frozen_by_me ? 'No money can leave. Unfreeze it from the phone you froze it on.'
                    : 'Bilyon froze it. Contact support to find out why.'} />
          {me?.user.frozen_by_me ? (
            <Button title="Unfreeze my wallet" loading={busy} onPress={() => void attempt(() =>
              api.withStepUp(confirm({title: 'Unfreeze your wallet'}), tok => api.unfreeze(tok)), 'Your wallet is open again')} />
          ) : null}
        </View>
      ) : null}
      <Section title="Opening and paying" style={{marginTop: 4}}>
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {pinDevice && signals?.biometrics !== 'none' ? (
            <>
              <ListItem title={bio.word === 'face' ? 'Face' : 'Fingerprint'} subtitle="Open Bilyon and confirm payments with it"
                        left={<Avatar name="bio" icon={bio.icon} />}
                        right={<Toggle value={pinDevice.biometrics} disabled={busy} label={`Use ${bio.word}`}
                                       onChange={on => void attempt(() => setBiometrics(on, confirm({title: `Turn on ${bio.word}`})))} />} />
              <Divider inset={56} />
            </>
          ) : null}
          <ListItem title={hasPin ? 'Change PIN' : 'No PIN yet'} subtitle={me?.user.phone
            ? formatPhone(me.user.phone) : 'Add a phone number in your profile to use a PIN'}
                    left={<Avatar name="pin" icon="lock" />} chevron={hasPin}
                    onPress={hasPin ? () => navigation.navigate('ChangePin') : undefined} />
          <Divider inset={56} />
          <ListItem title="Confirm every payment" subtitle="Even small ones"
                    left={<Avatar name="confirm" icon="shield" />}
                    right={<Toggle value={!!me?.user.always_confirm} label="Confirm every payment" onChange={async on => {
                                     if (!on && hasPin) {
                                       setPinError(null);
                                       setAskPin(true);
                                       return;
                                     }
                                     await attempt(() => api.setAlwaysConfirm(on));
                                   }} />} />
        </Card>
      </Section>
      {frozen ? null : (
        <Section title="Something wrong?">
          <Card>
            <Text variant="subhead">Lost your phone, or see something you didn't do?</Text>
            <Text variant="callout" tone="muted" style={{marginTop: 4, marginBottom: 14}}>
              Freezing stops all money leaving and signs out every device. You can still be paid, and you can undo it here.
            </Text>
            <Button title="Freeze my wallet" kind="danger" size="md" icon="lock" onPress={() => setFreezing(true)} />
          </Card>
        </Section>
      )}
      <Section title="Your phones">
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {phones.length === 0 ? <Text variant="callout" tone="muted" style={{paddingVertical: 14}}>None</Text>
            : phones.map((d, i) => (
              <View key={d.id}>
                {i ? <Divider inset={56} /> : null}
                <ListItem title={d.name || 'Phone'} subtitle={d.last_used_at ? `Last used ${relativeTime(d.last_used_at)}`
                  : `Added ${relativeTime(d.created_at)}`} left={<Avatar name="phone" icon="phone" />}
                          right={d.current ? <Pill label="This phone" tone="primary" /> : (
                            <Button title="Remove" kind="ghost" size="md" onPress={() => void ask({title: `Remove ${d.name || 'this phone'}?`,
                              message: 'It is signed out at once. To use Bilyon there again you need an SMS code and your PIN.',
                              yes: 'Remove', danger: true}).then(yes => (yes ? attempt(() => api.untrustDevice(d.id),
                              `${d.name || 'Phone'} removed and signed out`) : undefined))} />
                          )} />
              </View>
            ))}
        </Card>
        <Text variant="caption" tone="muted" style={{marginTop: 8}}>
          Each phone signs every request with a key inside its security chip. Nobody can sign in as you from anywhere else,
          even with your PIN.
        </Text>
      </Section>
      <Section title="Where you're signed in" action={sessions.length > 1 ? 'Sign out all' : undefined}
               onAction={() => void signOut(true)}>
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {sessions.map((s, i) => (
            <View key={s.id}>
              {i ? <Divider inset={56} /> : null}
              <ListItem title={s.device?.name ?? (s.method === 'passkey' ? 'Passkey sign-in' : 'Phone')}
                        subtitle={s.current ? 'This phone, now' : `Active ${relativeTime(s.last_seen_at ?? s.created_at)}`}
                        left={<Avatar name={s.method} icon={s.method === 'passkey' ? 'key' : 'phone'} />}
                        right={s.current ? <Pill label="Current" tone="primary" /> : (
                          <Button title="Sign out" kind="ghost" size="md" onPress={() => void attempt(() => api.revokeSession(s.id))} />
                        )} />
            </View>
          ))}
          {sessions.length ? <Divider inset={56} /> : null}
          <ListItem title="Sign in on a computer" subtitle="Scan the code on the website" left={<Avatar name="web" icon="globe" />}
                    chevron onPress={() => navigation.navigate('Scan')} />
        </Card>
      </Section>
      {keys === null || keys.length ? (
        <Section title="Passkeys">
          <Card padded={false} style={{paddingHorizontal: 16}}>
            {keys === null ? <SkeletonList rows={1} /> : keys.map((k, i) => (
              <View key={k.id}>
                {i ? <Divider inset={56} /> : null}
                <ListItem title={`Passkey ${i + 1}`} subtitle={k.last_used_at ? `Last used ${relativeTime(k.last_used_at)}`
                  : `Added ${relativeTime(k.created_at)}`} left={<Avatar name="key" icon="key" />}
                          right={keys.length > 1 || hasPin ? (
                            <Button title="Remove" kind="ghost" size="md" onPress={() => void attempt(() => api.removePasskey(k.id))} />
                          ) : <Pill label={k.backed_up ? 'Synced' : 'On this phone'} tone="success" />} />
              </View>
            ))}
          </Card>
        </Section>
      ) : null}
      <Section title="What happened lately">
        <Card padded={false} style={{paddingHorizontal: 16}}>
          {events === null ? <SkeletonList rows={4} /> : events.length === 0 ? (
            <EmptyState icon="shield" title="Nothing yet" />
          ) : events.slice(0, 30).map((e, i) => {
            const m = EVENT[e.kind] ?? {label: e.kind.replace(/_/g, ' ').toLowerCase(), icon: 'shield' as IconName};
            return (
              <View key={e.id}>
                {i ? <Divider inset={56} /> : null}
                <ListItem title={m.label} subtitle={[relativeTime(e.created_at), e.ip && `from ${e.ip}`].filter(Boolean).join(', ')}
                          left={<Avatar name={e.kind} icon={m.icon} />}
                          right={m.alert ? <Pill label="Was this you?" tone="warning" /> : undefined} />
              </View>
            );
          })}
        </Card>
      </Section>
      <Sheet visible={askPin} onClose={() => setAskPin(false)} title="Enter your PIN">
        <Text variant="callout" tone="muted" style={{marginBottom: 12}}>
          Turning this off lets small payments go through without asking.
        </Text>
        <PinPad compact error={pinError} onComplete={async pin => {
          try {
            await api.setAlwaysConfirm(false, pin);
            await refresh();
            setAskPin(false);
          } catch (e) {
            setPinError(errorText(e));
          }
        }} />
      </Sheet>
      <Sheet visible={freezing} onClose={() => setFreezing(false)} title="Freeze your wallet?">
        <Text tone="muted" style={{marginBottom: 18}}>
          Every phone and computer is signed out, and no money can leave until you unfreeze it on this phone with your PIN.
          People can still pay you.
        </Text>
        <Button title="Freeze my wallet" kind="danger" loading={busy} onPress={async () => {
          setBusy(true);
          try {
            await api.freeze();
            setFreezing(false);
            await signOut();
          } catch (e) {
            toast({tone: 'danger', title: errorText(e)});
          } finally {
            setBusy(false);
          }
        }} />
        <Button title="Keep it open" kind="ghost" style={{marginTop: 10}} onPress={() => setFreezing(false)} />
      </Sheet>
    </Screen>
  );
}
