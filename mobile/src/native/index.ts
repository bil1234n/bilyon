/**
 * Picks native implementations when the platform modules are linked, otherwise the simulator.
 * Touch-to-pay (`radio`) is real NFC + Bluetooth on phones. UWB, used only by the flick gesture to aim at somebody
 * across a room, is simulated everywhere: the interface in ./types is what a NearbyInteraction / androidx.core.uwb
 * module has to fulfil.
 */
import {NativeEventEmitter, NativeModules, Platform, Vibration} from 'react-native';
import {askLocation} from './permissions';
import {Passkey} from 'react-native-passkey';
import {fromB64u, b64u} from '../lib/bytes';
import {derToRaw, kidFor, Signer} from '../lib/cose';
import {CurveNativeModule, setNativeCurve} from '../lib/curve';
import type {AuthenticationResponseJSON, RegistrationResponseJSON} from '../lib/webauthn';
import {SensorSimulator} from '../simulator/SensorSimulator';
import {TeeSimulator} from '../simulator/TeeSimulator';
import {channelRadio} from '../touch/channelRadio';
import {NativeTouchRadio, TouchNativeModule} from '../touch/nativeRadio';
import type {
  Hardware,
  Haptics,
  HapticKind,
  MotionSample,
  MotionSource,
  GuardNativeModule,
  KeyLevel,
  OneSignature,
  PasskeyProvider,
  Place,
  SecureKeyNativeModule,
  SecureKeyStore,
  SecureStoreNativeModule,
  Voice,
} from './types';

export class NativeSecureKeys implements SecureKeyStore {
  readonly hardwareBacked: Promise<boolean>;
  constructor(private readonly mod: SecureKeyNativeModule) {
    this.hardwareBacked = mod.isHardwareBacked().catch(() => false);
  }

  level(alias: string): Promise<KeyLevel> {
    return this.mod.keyLevel(alias).catch(() => 'software' as const);
  }

  async getOrCreateSigner(alias: string, o: {userAuth?: boolean} = {}): Promise<Signer> {
    const publicKey = fromB64u(await this.mod.generateKey(alias, o.userAuth ?? true));
    const mod = this.mod;
    return {
      kid: kidFor(publicKey),
      publicKey,
      async sign(message: Uint8Array, reason: string): Promise<Uint8Array> {
        return derToRaw(fromB64u(await mod.sign(alias, b64u(message), reason)));
      },
    };
  }

  async authorizeOnce(alias: string, reason: string, o: {pinChecked?: boolean} = {}): Promise<OneSignature> {
    const {publicKey, kid, sign} = await this.getOrCreateSigner(alias);
    if (o.pinChecked) {
      let left = 1;
      return {publicKey, kid, discard: () => {
        left = 0;
      }, sign: async message => {
        if (left-- < 1) {
          throw new Error('This confirmation was already used');
        }
        return sign(message, reason);
      }};
    }
    const handle = await this.mod.authorize(alias, reason);
    const mod = this.mod;
    let used = false;
    return {
      publicKey,
      kid,
      async sign(message: Uint8Array): Promise<Uint8Array> {
        if (used) {
          throw new Error('This confirmation was already used');
        }
        used = true;
        return derToRaw(fromB64u(await mod.signAuthorized(handle, b64u(message))));
      },
      discard: () => {
        used = true;
        void mod.discardAuthorized(handle).catch(() => undefined);
      },
    };
  }

  async mac(alias: string, message: Uint8Array): Promise<Uint8Array> {
    return fromB64u(await this.mod.mac(alias, b64u(message)));
  }

  async deleteKey(alias: string): Promise<void> {
    await this.mod.deleteKey(alias);
  }
}

export function nativePasskeys(): PasskeyProvider {
  return {
    create: async o => (await Passkey.create(o as never)) as unknown as RegistrationResponseJSON,
    get: async o => (await Passkey.get(o as never)) as unknown as AuthenticationResponseJSON,
  };
}

function nativeMotion(mod: {start(hz: number): Promise<boolean>; stop(): Promise<boolean>}): MotionSource {
  const emitter = new NativeEventEmitter(mod as never);
  return {
    start: async hz => {
      await mod.start(hz);
    },
    stop: async () => {
      await mod.stop();
    },
    subscribe: cb => {
      const sub = emitter.addListener('BilyonMotionSample', (s: MotionSample) => cb(s));
      return () => sub.remove();
    },
  };
}

const PATTERNS: Record<HapticKind, number | number[]> = {
  selection: 10, lock: [0, 15, 40, 15], impact: 35, success: [0, 20, 60, 40], error: [0, 60, 50, 60],
};

export const vibrationHaptics: Haptics = {
  play: kind => Vibration.vibrate(PATTERNS[kind] as never),
};

/** The browser's own speech engine, for the web demo. */
function browserVoice(): Voice | null {
  const g = globalThis as unknown as {speechSynthesis?: {speak(u: unknown): void; getVoices(): {lang: string}[]};
    SpeechSynthesisUtterance?: new (text: string) => {lang: string; rate: number}};
  const {speechSynthesis: synth, SpeechSynthesisUtterance: Utterance} = g;
  if (!synth || !Utterance) {
    return null;
  }
  return {speak: async (text, language) => {
    if (language === 'am' && !synth.getVoices().some(v => v.lang.startsWith('am'))) {
      return false;
    }
    const u = new Utterance(text);
    u.lang = language === 'am' ? 'am-ET' : 'en-US';
    synth.speak(u);
    return true;
  }};
}

const simulatedGuard = (tee: TeeSimulator): GuardNativeModule => ({
  signals: async () => ({rooted: false, emulator: true, debugger: false, hooked: false, screen_lock: true,
    biometrics: !tee.enrolled ? 'none' : Platform.OS === 'ios' ? 'face' : 'fingerprint'}),
  protectScreen: () => undefined,
});

/** Every simulated phone sits at the same table in Bole. */
const simulatedPlace: Place = {current: async () => ({lat: 8.99473, lon: 38.78972})};

const nativePlace = (mod: Place): Place => ({
  current: async () => ((await askLocation()) ? mod.current().catch(() => null) : null),
});

export interface SimulatorHandles {
  tee: TeeSimulator;
  sensors: SensorSimulator;
}

export function createHardware(opts: {origin: string; forceSimulator?: boolean; kv?: import('../simulator/TeeSimulator').KV}
): {hardware: Hardware; simulator: SimulatorHandles} {
  const sensors = new SensorSimulator();
  const tee = new TeeSimulator(opts.origin, opts.kv);
  const secureMod = NativeModules.BilyonSecureKey as SecureKeyNativeModule | undefined;
  const motionMod = NativeModules.BilyonMotion as {start(hz: number): Promise<boolean>; stop(): Promise<boolean>} |
    undefined;
  const vaultMod = NativeModules.BilyonVault as SecureStoreNativeModule | undefined;
  const guardMod = NativeModules.BilyonGuard as GuardNativeModule | undefined;
  const touchMod = NativeModules.BilyonTouch as TouchNativeModule | undefined;
  const voiceMod = NativeModules.BilyonVoice as Voice | undefined;
  const placeMod = NativeModules.BilyonPlace as Place | undefined;
  setNativeCurve(!opts.forceSimulator && NativeModules.BilyonCurve ? NativeModules.BilyonCurve as CurveNativeModule : null);
  let passkeysNative = false;
  try {
    passkeysNative = !opts.forceSimulator && Platform.OS !== 'web' && Passkey.isSupported();
  } catch {
    passkeysNative = false;
  }
  const useNativeKeys = !opts.forceSimulator && !!secureMod;
  const hardware: Hardware = {
    mode: useNativeKeys && passkeysNative ? 'native' : 'simulator',
    secureKeys: useNativeKeys && secureMod ? new NativeSecureKeys(secureMod) : tee,
    passkeys: passkeysNative ? nativePasskeys() : tee.passkeys(),
    motion: !opts.forceSimulator && motionMod ? nativeMotion(motionMod) : sensors.motion(),
    uwb: sensors.uwb(),
    nfc: sensors.nfc(),
    haptics: vibrationHaptics,
    secureStore: !opts.forceSimulator && vaultMod ? {
      getItem: k => vaultMod.getItem(k),
      setItem: async (k, v) => {
        await vaultMod.setItem(k, v);
      },
      removeItem: async k => {
        await vaultMod.removeItem(k);
      },
    } : null,
    guard: !opts.forceSimulator && guardMod ? guardMod : simulatedGuard(tee),
    radio: !opts.forceSimulator && touchMod ? new NativeTouchRadio(touchMod)
      : Platform.OS === 'web' ? channelRadio() : null,
    place: !opts.forceSimulator && placeMod ? nativePlace(placeMod) : simulatedPlace,
    voice: voiceMod ? {speak: (t, l) => voiceMod.speak(t, l)} : Platform.OS === 'web' ? browserVoice() : null,
  };
  return {hardware, simulator: {tee, sensors}};
}
