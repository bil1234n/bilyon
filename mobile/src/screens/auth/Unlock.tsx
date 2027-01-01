/**
 * The screen you see every time: "Selam, Abebe", six stitches and a keypad, with fingerprint or face one tap away.
 * It works without internet too (the security chip checks the PIN), so offline money is always within reach.
 *
 * Before anyone types a PIN it asks the server, signed by this phone, whether the account was changed from another
 * phone. If so it says so here, where the owner will see it, with one button that freezes everything.
 */
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {View} from 'react-native';
import {ApiError, DeviceStatus} from '../../api/client';
import {formatPhone} from '../../auth/deviceStore';
import {biometricName} from '../../lib/biometrics';
import {firstName, relativeTime} from '../../lib/format';
import {useApp} from '../../state/AppContext';
import {Avatar, Button, Text} from '../../ui/components';
import {Icon} from '../../ui/Icon';
import {PinPad, PinPadHandle} from '../../ui/PinPad';
import {useTheme} from '../../ui/theme';
import {errorText} from '../errors';
import {AuthShell, PadLink} from './AuthShell';

export function pinError(e: unknown): string {
  if (e instanceof ApiError && e.code === 'PIN_INVALID') {
    const left = Number(e.detail.attempts_remaining ?? 0);
    return left > 0 ? `Wrong PIN. ${left} ${left === 1 ? 'try' : 'tries'} left.` : 'Wrong PIN.';
  }
  return errorText(e);
}

export function Unlock({onSwitch, onForgot, onForgotten, testID}: {
  /** Use another number. */ onSwitch(): void; onForgot(): void;
  /** The server doesn't trust this phone any more. */ onForgotten(): void; testID?: string;
}): React.JSX.Element | null {
  const t = useTheme();
  const {api, pinDevice, signals, actAs, unlockWithPin, unlockWithBiometrics, forgetDevice} = useApp();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<DeviceStatus | null>(null);
  const [frozen, setFrozen] = useState(false);
  const pad = useRef<PinPadHandle>(null);
  const asked = useRef(false);
  const bio = biometricName(signals);
  const canBio = !!pinDevice?.biometrics && signals?.biometrics !== 'none';

  const run = useCallback(async (open: () => Promise<void>): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await open();
    } catch (e) {
      const code = (e as {code?: string}).code;
      if (code === 'DEVICE_NOT_TRUSTED') {
        await forgetDevice();
        onForgotten();
        return;
      }
      setError(code === 'USER_VERIFICATION_FAILED' ? null
        : code === 'PIN_NEEDED' ? 'Enter your PIN this time. We ask for it once a week.'
          : code === 'BIO_INVALID' || code === 'BIO_NOT_ENABLED' || code === 'NO_BIOMETRICS' ? `The ${bio.word}s on this phone changed. Enter your PIN.`
            : pinError(e));
    } finally {
      setBusy(false);
    }
  }, [bio.word, forgetDevice, onForgotten]);

  // Offer the fingerprint straight away, once, like opening the phone itself.
  useEffect(() => {
    if (canBio && !asked.current) {
      asked.current = true;
      void run(unlockWithBiometrics);
    }
  }, [canBio, run, unlockWithBiometrics]);

  const phone = pinDevice?.phone;
  const deviceId = pinDevice?.device_id;
  useEffect(() => {
    if (!phone || !deviceId) {
      return;
    }
    actAs(phone);
    api.deviceStatus(phone, deviceId).then(s => {
      setStatus(s);
      setFrozen(s.frozen);
    }).catch(() => undefined); // offline, or a brand-new server: the PIN screen works without it
  }, [actAs, api, phone, deviceId]);

  if (!pinDevice) {
    return null;
  }
  const changed = status?.pin_reset_elsewhere
    ? `Your PIN was changed on another phone ${relativeTime(status.pin_reset_elsewhere)}.`
    : status?.new_phone ? `${status.new_phone.name || 'Another phone'} was added to your wallet ${relativeTime(status.new_phone.at)}.`
      : null;

  return (
    <View style={{flex: 1}} testID={testID}>
      <AuthShell seed={pinDevice.handle || pinDevice.phone}
                 right={<Text variant="callout" color={t.c.onHero} onPress={onSwitch}
                              accessibilityLabel="Use another number">Not you?</Text>}
                 above={<View style={{marginBottom: 14}}><Avatar name={pinDevice.display_name || '?'} size={60} /></View>}
                 title={`Selam, ${firstName(pinDevice.display_name) || pinDevice.display_name}`} titleTestID="welcome-name"
                 message={formatPhone(pinDevice.phone)}
                 pad={<PinPad ref={pad} tone="hero" busy={busy} error={error}
                              onComplete={pin => run(() => unlockWithPin(pin))}
                              onBiometric={canBio ? () => run(unlockWithBiometrics) : undefined}
                              biometricIcon={bio.icon} />}
                 action={<PadLink label="Forgot PIN?" onPress={onForgot} />}>
        {frozen ? (
          <Notice icon="lock" text="Your wallet is frozen. Enter your PIN to look inside; no money can leave until you unfreeze it." />
        ) : changed ? (
          <Notice icon="alert" text={`${changed} If that wasn't you, freeze your wallet now.`}>
            <Button title="Freeze my wallet" size="md" tone="hero" onPress={() => {
              api.freezeFromDevice(pinDevice.phone, pinDevice.device_id).then(() => setFrozen(true))
                .catch(e => setError(errorText(e)));
            }} />
          </Notice>
        ) : null}
      </AuthShell>
    </View>
  );
}

function Notice({icon, text, children}: {icon: 'lock' | 'alert'; text: string; children?: React.ReactNode}):
  React.JSX.Element {
  const t = useTheme();
  return (
    <View accessibilityRole="alert" style={{marginTop: 18, padding: 14, borderRadius: 14, backgroundColor: t.c.heroRaised,
      gap: 12}}>
      <View style={{flexDirection: 'row', gap: 10}}>
        <Icon name={icon} size={20} color={t.c.primary} />
        <Text variant="callout" color={t.c.onHero} style={{flex: 1}}>{text}</Text>
      </View>
      {children}
    </View>
  );
}
