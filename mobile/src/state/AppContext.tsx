import AsyncStorage from '@react-native-async-storage/async-storage';
import React, {createContext, useCallback, useContext, useEffect, useMemo, useRef, useState} from 'react';
import {Platform} from 'react-native';
import {EventStream, UserEvent} from '../api/events';
import {BilyonApi, Me, NetworkError, PhoneSession, Session} from '../api/client';
import {bioAlias, DeviceAuth, deviceAlias, EnrolFields} from '../auth/deviceAuth';
import {deviceName, forgetPinDevice, installId, loadPinDevice, PinDevice, recallPinDevice, savePinDevice}
  from '../auth/deviceStore';
import {LocalPin} from '../auth/localPin';
import {config} from '../config';
import type {Signer} from '../lib/cose';
import {createHardware, SimulatorHandles} from '../native';
import type {DeviceSignals, Hardware} from '../native/types';
import {scopedStore} from '../offline/scoped';
import type {KeyValueStore} from '../offline/types';
import {OfflineWallet} from '../offline/wallet';
import {Emitter} from '../simulator/Emitter';
import type {ThemePreference} from '../ui/theme';

/** The account whose keys sign for passkey sign-ins (we don't know who it is until afterwards). */
export const PASSKEY_ACCOUNT = 'passkey';

/** What survives a restart. Kept in the Keychain / Keystore-encrypted storage on a real phone. */
interface StoredSession extends Session {
  account: string;
}

export interface AppState {
  api: BilyonApi;
  hardware: Hardware;
  simulator: SimulatorHandles;
  kv: KeyValueStore;
  /** Encrypted storage (plain storage in the simulator and the browser demo). */
  secure: KeyValueStore;
  session: Session | null;
  me: Me | null;
  ready: boolean;
  /** Signed in, but the app is showing the PIN screen (just opened, or it was in the background for a while). */
  locked: boolean;
  lock(): void;
  setSession(s: Session | null, account?: string): Promise<void>;
  refresh(): Promise<void>;
  /** Offline money on this phone. Works without internet once it has been opened with internet. */
  offline(): Promise<OfflineWallet>;
  contacts: Record<string, string>;
  rememberContact(handle: string, userId: string): Promise<void>;
  setApiBaseUrl(url: string): void;
  /** Live server events (balance changes, incoming requests, ...); returns an unsubscribe function. */
  onEvent(fn: (e: UserEvent) => void): () => void;
  liveStatus: EventStream['status'];
  /** Connected to an online test system: the money is pretend, and the app says so before you sign in. */
  testSystem: boolean;
  pendingRequests: number;
  refreshRequests(): Promise<void>;
  themePreference: ThemePreference;
  setThemePreference(p: ThemePreference): void;

  // ---- this phone and its owner
  /** Who signed in here last (for "Selam, Abebe"), if their number was SMS-verified on this phone. */
  pinDevice: PinDevice | null;
  signals: DeviceSignals | null;
  /** This phone's keys for one account; from now on requests are signed with them. */
  actAs(account: string): DeviceAuth;
  /** The key this session signs with (also printed on this phone's name card for touch-to-pay). */
  deviceSigner(): Promise<Signer>;
  /** What this phone sends to join an account: its public key, and proof that it holds the private half. */
  enrolment(account: string, ticket: string): Promise<EnrolFields>;
  /** Adopt a session from phone / PIN / fingerprint sign-in. `pin` (just checked by the server) also becomes the
   *  offline PIN. */
  signInWithPhone(s: PhoneSession, phone: string, pin?: string): Promise<void>;
  /** Open with fingerprint or face. With no internet it opens what is on the phone. */
  unlockWithBiometrics(): Promise<void>;
  /** Open with the PIN, checked by the server, or by the security chip when there is no internet. */
  unlockWithPin(pin: string): Promise<void>;
  setBiometrics(on: boolean, confirm: Parameters<BilyonApi['withStepUp']>[0]): Promise<void>;
  /** PIN check without internet, for offline payments. */
  localPin(): LocalPin | null;
  signOut(everywhere?: boolean): Promise<void>;
  /** The server no longer trusts this phone for the account: drop what we keep for it. */
  forgetDevice(): Promise<void>;
  /** True (and selected) when this number was already verified on this phone, so its PIN is enough. */
  knownDevice(phone: string): Promise<boolean>;
}

const Ctx = createContext<AppState | null>(null);

/** Settings and caches. Anything worth stealing goes to `secure` instead; private keys never touch storage at all. */
export const asyncStorageKV: KeyValueStore = {
  getItem: k => AsyncStorage.getItem(k),
  setItem: (k, v) => AsyncStorage.setItem(k, v),
  removeItem: k => AsyncStorage.removeItem(k),
};

export class OfflineUnlockError extends Error {
  constructor(public readonly left: number | null) {
    super(left === null ? 'No internet, and too many wrong PINs. Connect to the internet to sign in.'
      : `Wrong PIN. ${left} ${left === 1 ? 'try' : 'tries'} left without internet.`);
  }
}

const isOffline = (e: unknown): boolean => e instanceof NetworkError;

export function AppProvider({children, overrides}: {children: React.ReactNode;
  overrides?: Partial<Pick<AppState, 'api' | 'hardware' | 'kv'>> & {simulator?: SimulatorHandles;
    disableLive?: boolean; /** Tests start inside the app. */ startUnlocked?: boolean}}): React.JSX.Element {
  const disableLive = overrides?.disableLive ?? false;
  const startUnlocked = overrides?.startUnlocked ?? false;
  const kv = overrides?.kv ?? asyncStorageKV;
  const built = useMemo(() => createHardware({origin: config.simulatorOrigin, kv}), [kv]);
  const hardware = overrides?.hardware ?? built.hardware;
  const simulator = overrides?.simulator ?? built.simulator;
  const secure = hardware.secureStore ?? kv;
  const api = useMemo(() => overrides?.api ?? new BilyonApi(config.apiBaseUrl), [overrides?.api]);
  const [session, setSessionState] = useState<StoredSession | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [ready, setReady] = useState(false);
  const [locked, setLocked] = useState(false);
  const [contacts, setContacts] = useState<Record<string, string>>({});
  const offlineRef = useRef<Promise<OfflineWallet> | null>(null);
  const auth = useRef<DeviceAuth | null>(null);
  const bus = useMemo(() => new Emitter<UserEvent>(), []);
  const [liveStatus, setLiveStatus] = useState<EventStream['status']>('idle');
  const [pendingRequests, setPendingRequests] = useState(0);
  const [themePreference, setThemePref] = useState<ThemePreference>('system');
  const [pinDevice, setPinDevice] = useState<PinDevice | null>(null);
  const [signals, setSignals] = useState<DeviceSignals | null>(null);
  const [testSystem, setTestSystem] = useState(false);

  useEffect(() => {
    let alive = true;
    api.serverInfo?.().then(i => alive && setTestSystem(!!i.test_system), () => undefined); // offline: no label, no harm
    return () => {
      alive = false;
    };
  }, [api]);

  const actAs = useCallback((account: string): DeviceAuth => {
    if (auth.current?.account !== account) {
      auth.current = new DeviceAuth(hardware.secureKeys, account);
    }
    api.signer = auth.current;
    return auth.current;
  }, [api, hardware]);

  useEffect(() => {
    let alive = true;
    (async () => {
      await simulator.tee.restore().catch(() => undefined);
      const [rawSession, rawContacts, rawTheme, device, sig] = await Promise.all([secure.getItem('bilyon.session'),
        kv.getItem('bilyon.contacts'), kv.getItem('bilyon.theme'), loadPinDevice(kv),
        hardware.guard.signals().catch(() => null)]);
      if (!alive) {
        return;
      }
      const s = rawSession ? (JSON.parse(rawSession) as StoredSession) : null;
      if (s?.account) {
        actAs(s.account);
        api.token = s.session_token;
        setLocked(!startUnlocked && device?.user_id === s.user.id); // before the session, so nothing shows in between
        setSessionState(s);
      } else if (device) {
        actAs(device.phone);
      }
      if (rawContacts) {
        setContacts(JSON.parse(rawContacts));
      }
      if (rawTheme === 'light' || rawTheme === 'dark' || rawTheme === 'system') {
        setThemePref(rawTheme);
      }
      setPinDevice(device);
      setSignals(sig);
      setReady(true);
    })();
    return () => {
      alive = false;
    };
  }, [api, kv, secure, simulator, hardware, actAs, startUnlocked]);

  const setSession = useCallback(async (s: Session | null, account?: string) => {
    if (s) {
      actAs(account ?? auth.current?.account ?? PASSKEY_ACCOUNT);
    }
    api.token = s?.session_token ?? null;
    offlineRef.current = null;
    const stored = s ? {user: s.user, session_token: s.session_token, account: auth.current?.account ?? PASSKEY_ACCOUNT}
      : null;
    setSessionState(stored);
    setLocked(false);
    setMe(m => (s && m?.user.id === s.user.id ? m : null)); // unlocking doesn't blank the screen underneath
    if (stored) {
      await secure.setItem('bilyon.session', JSON.stringify(stored));
    } else {
      await secure.removeItem('bilyon.session');
    }
  }, [api, secure, actAs]);

  const refresh = useCallback(async () => {
    if (!api.token) {
      return;
    }
    try {
      setMe(await api.me());
    } catch (e) {
      if ((e as {status?: number}).status === 401) {
        await setSession(null);
      } else {
        throw e;
      }
    }
  }, [api, setSession]);

  const offline = useCallback((): Promise<OfflineWallet> => {
    if (!session) {
      return Promise.reject(new Error('Sign in first'));
    }
    offlineRef.current ??= OfflineWallet.open({api, keys: hardware.secureKeys,
      store: scopedStore(secure, session.user.id), userId: session.user.id}).catch(e => {
      offlineRef.current = null;
      throw e;
    });
    return offlineRef.current;
  }, [api, hardware, secure, session]);

  const localPin = useCallback(() => (session ? new LocalPin(hardware.secureKeys, secure, session.user.id) : null),
    [hardware, secure, session]);

  const rememberContact = useCallback(async (handle: string, userId: string) => {
    setContacts(prev => {
      const next = {...prev, [handle]: userId};
      void kv.setItem('bilyon.contacts', JSON.stringify(next));
      return next;
    });
  }, [kv]);

  const setApiBaseUrl = useCallback((url: string) => {
    api.baseUrl = url.replace(/\/$/, '');
  }, [api]);

  const refreshRequests = useCallback(async () => {
    if (!api.token) {
      return;
    }
    try {
      setPendingRequests((await api.requests('incoming', 'PENDING')).items.length);
    } catch {
      // offline: keep the last known count
    }
  }, [api]);

  // Live events for the signed-in user: keep balances and the request badge current, and settle offline money.
  const token = session?.session_token;
  useEffect(() => {
    if (!token || locked || disableLive) {
      return;
    }
    const stream = new EventStream({baseWsUrl: api.wsBase, ticket: () => api.socketTicket(),
      onStatus: setLiveStatus});
    const unsub = stream.subscribe(e => {
      if (e.event === 'balance.updated' || e.event === 'resync') {
        void refresh().catch(() => undefined);
      }
      if (e.event === 'request.received' || e.event === 'request.updated' || e.event === 'resync') {
        void refreshRequests();
      }
      if (e.event === 'resync') { // back online
        void offline().then(w => w.sync(true)).catch(() => undefined);
      }
      bus.emit(e);
    });
    stream.start();
    return () => {
      unsub();
      stream.stop();
      setLiveStatus('closed');
    };
  }, [token, locked, api, bus, refresh, refreshRequests, offline, disableLive]);

  const setThemePreference = useCallback((p: ThemePreference) => {
    setThemePref(p);
    void kv.setItem('bilyon.theme', p);
  }, [kv]);

  // ---------------------------------------------------------------- this phone

  const deviceSigner = useCallback(() => (auth.current ?? actAs(PASSKEY_ACCOUNT)).signer(), [actAs]);

  const enrolment = useCallback(async (account: string, ticket: string) =>
    actAs(account).enrolFields(ticket, {deviceId: await installId(kv), name: deviceName(), platform: Platform.OS,
      signals: await hardware.guard.signals()}), [actAs, hardware, kv]);

  const signInWithPhone = useCallback(async (s: PhoneSession, phone: string, pin?: string) => {
    const number = s.user.phone ?? phone;
    const d: PinDevice = {phone: number, device_id: s.device?.device_id ?? await installId(kv), user_id: s.user.id,
      display_name: s.user.display_name, handle: s.user.handle, biometrics: s.device?.biometrics ?? false};
    await savePinDevice(kv, d);
    setPinDevice(d);
    if (pin) {
      await new LocalPin(hardware.secureKeys, secure, s.user.id).remember(pin).catch(() => undefined);
    }
    await setSession({user: s.user, session_token: s.session_token}, phone);
  }, [hardware, kv, secure, setSession]);

  const unlockWithPin = useCallback(async (pin: string) => {
    if (!pinDevice) {
      return;
    }
    const kept = api.token;
    actAs(pinDevice.phone);
    try {
      const s = await api.pinLogin({phone: pinDevice.phone, device_id: pinDevice.device_id, pin,
        signals: {...(await hardware.guard.signals().catch(() => ({})))}});
      await signInWithPhone(s, pinDevice.phone, pin);
    } catch (e) {
      api.token = kept;
      if (!isOffline(e) || session?.user.id !== pinDevice.user_id) {
        throw e;
      }
      const r = await new LocalPin(hardware.secureKeys, secure, pinDevice.user_id).check(pin);
      if (r === 'unset') {
        throw e;
      }
      if (r !== 'ok') {
        throw new OfflineUnlockError(r === 'locked' ? null : r.left);
      }
      setLocked(false);
    }
  }, [actAs, api, hardware, pinDevice, secure, session, signInWithPhone]);

  const unlockWithBiometrics = useCallback(async () => {
    if (!pinDevice) {
      return;
    }
    const kept = api.token;
    try {
      const s = await api.bioLogin(actAs(pinDevice.phone), pinDevice.phone, pinDevice.device_id);
      await signInWithPhone(s, pinDevice.phone);
    } catch (e) {
      api.token = kept;
      if (!isOffline(e) || session?.user.id !== pinDevice.user_id) {
        throw e;
      }
      setLocked(false); // the match itself happened in the chip before we tried the network
    }
  }, [actAs, api, pinDevice, session, signInWithPhone]);

  const setBiometrics = useCallback<AppState['setBiometrics']>(async (on, confirm) => {
    if (!session || !pinDevice) {
      return;
    }
    const a = actAs(pinDevice.phone);
    if (on) {
      const key = await a.newBioKey(session.user.id);
      await api.withStepUp(confirm, tok => api.enableBiometrics(key, tok));
    } else {
      await api.disableBiometrics();
      await hardware.secureKeys.deleteKey(bioAlias(pinDevice.phone)).catch(() => undefined);
    }
    const d = {...pinDevice, biometrics: on};
    await savePinDevice(kv, d);
    setPinDevice(d);
  }, [actAs, api, hardware, kv, pinDevice, session]);

  const signOut = useCallback(async (everywhere = false) => {
    await api.logout(everywhere).catch(() => undefined); // offline sign-out still clears this phone
    await setSession(null);
  }, [api, setSession]);

  const forgetDevice = useCallback(async () => {
    if (pinDevice) {
      await hardware.secureKeys.deleteKey(bioAlias(pinDevice.phone)).catch(() => undefined);
      await hardware.secureKeys.deleteKey(deviceAlias(pinDevice.phone)).catch(() => undefined);
      await new LocalPin(hardware.secureKeys, secure, pinDevice.user_id).forget();
    }
    auth.current = null;
    api.signer = null;
    await forgetPinDevice(kv);
    setPinDevice(null);
    await setSession(null);
  }, [api, hardware, kv, pinDevice, secure, setSession]);

  const knownDevice = useCallback(async (phone: string) => {
    const d = await recallPinDevice(kv, phone);
    if (d) {
      setPinDevice(d);
    }
    actAs(phone);
    return !!d;
  }, [actAs, kv]);

  const lock = useCallback(() => setLocked(true), []);

  const value: AppState = {api, hardware, simulator, kv, secure, session, me, ready, locked, lock, setSession, refresh,
    offline, contacts, rememberContact, setApiBaseUrl, onEvent: fn => bus.subscribe(fn), liveStatus, testSystem, pendingRequests,
    refreshRequests, themePreference, setThemePreference, pinDevice, signals, actAs, deviceSigner, enrolment, signInWithPhone,
    unlockWithBiometrics, unlockWithPin, setBiometrics, localPin, signOut, forgetDevice, knownDevice};
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useApp(): AppState {
  const v = useContext(Ctx);
  if (!v) {
    throw new Error('useApp outside AppProvider');
  }
  return v;
}
