/**
 * Hardware abstraction. Every capability has a native implementation (when the platform module is
 * linked) and a simulator implementation with identical semantics, chosen in src/native/index.ts.
 */
import type {Signer} from '../lib/cose';
import type {KeyValueStore} from '../offline/types';
import type {TouchRadio} from '../touch/radio';
import type {
  AuthenticationResponseJSON,
  CreationOptionsJSON,
  RegistrationResponseJSON,
  RequestOptionsJSON,
} from '../lib/webauthn';

export type Unsubscribe = () => void;

/** How well a key is protected: a separate security chip, the phone's trusted zone, Apple's Secure Enclave, or
 *  plain software (simulator, browser demo). The server refuses `software` in production. */
export type KeyLevel = 'strongbox' | 'tee' | 'enclave' | 'software';

/** NativeModules.BilyonSecureKey (Secure Enclave / Android Keystore). Private keys never leave the chip. */
export interface SecureKeyNativeModule {
  isHardwareBacked(): Promise<boolean>;
  keyLevel(alias: string): Promise<KeyLevel>;
  /** base64url 65-byte P-256 point. With userAuth, every signature needs a fingerprint / face match. */
  generateKey(alias: string, userAuth: boolean): Promise<string>;
  getPublicKey(alias: string): Promise<string | null>;
  /** base64url DER signature; prompts when the key needs a match. */
  sign(alias: string, messageB64u: string, reason: string): Promise<string>;
  /** Prompt now, sign later: the match unlocks exactly one signature, for at most a minute. Rejects with code
   *  NO_BIOMETRICS when the phone has no fingerprint or face set up. */
  authorize(alias: string, reason: string): Promise<string>;
  signAuthorized(handle: string, messageB64u: string): Promise<string>;
  discardAuthorized(handle: string): Promise<boolean>;
  /** HMAC-SHA256 with a non-exportable key (used to check the PIN with no internet). */
  mac(alias: string, messageB64u: string): Promise<string>;
  deleteKey(alias: string): Promise<boolean>;
}

/** NativeModules.BilyonVault: small secrets encrypted by the Keystore / kept in the Keychain. */
export interface SecureStoreNativeModule {
  getItem(key: string): Promise<string | null>;
  setItem(key: string, value: string): Promise<boolean>;
  removeItem(key: string): Promise<boolean>;
}

/** NativeModules.BilyonGuard: what we can tell about the phone, and screen protection. */
export interface GuardNativeModule {
  signals(): Promise<DeviceSignals>;
  /** Blocks screenshots, screen recording and the app-switcher preview while on. */
  protectScreen(on: boolean): void;
}

export interface DeviceSignals {
  rooted: boolean;
  emulator: boolean;
  debugger: boolean;
  /** A known hooking framework or an accessibility service we don't recognise is active. */
  hooked: boolean;
  screen_lock: boolean;
  biometrics: 'face' | 'fingerprint' | 'none';
}

/** A fingerprint / face match that has happened and is good for one signature. */
export interface OneSignature {
  readonly publicKey: Uint8Array;
  readonly kid: string;
  sign(message: Uint8Array): Promise<Uint8Array>;
  /** Throw the match away (screen closed, minute passed). */
  discard(): void;
}

export interface SecureKeyStore {
  readonly hardwareBacked: Promise<boolean>;
  level(alias: string): Promise<KeyLevel>;
  /** Creates (or returns) a P-256 key. `userAuth` (default) asks for fingerprint / face on every signature;
   *  without it the key just proves "this is the same phone". */
  getOrCreateSigner(alias: string, o?: {userAuth?: boolean}): Promise<Signer>;
  /** Ask for fingerprint / face now; the result signs one message within the next minute, without a prompt. Rejects
   *  with NO_BIOMETRICS on a phone that has neither: check the PIN (LocalPin) and call again with `pinChecked`. */
  authorizeOnce(alias: string, reason: string, o?: {pinChecked?: boolean}): Promise<OneSignature>;
  mac(alias: string, message: Uint8Array): Promise<Uint8Array>;
  deleteKey(alias: string): Promise<void>;
}

/** FIDO2 platform authenticator (passkeys). */
export interface PasskeyProvider {
  create(options: CreationOptionsJSON): Promise<RegistrationResponseJSON>;
  get(options: RequestOptionsJSON): Promise<AuthenticationResponseJSON>;
}

/** Linear acceleration without gravity (m/s^2) + rotation rate (rad/s), device frame:
 *  +X right, +Y toward the top edge (the "pointing" direction), +Z out of the screen. */
export interface MotionSample {
  t: number; // ms, monotonic
  ax: number;
  ay: number;
  az: number;
  gx: number;
  gy: number;
  gz: number;
}

export interface MotionSource {
  start(hz: number): Promise<void>;
  stop(): Promise<void>;
  subscribe(cb: (s: MotionSample) => void): Unsubscribe;
}

/** One UWB ranging fix to a peer (Apple NearbyInteraction / androidx.core.uwb). */
export interface UwbFix {
  t: number;
  peerId: string;
  distanceM: number;
  azimuthDeg: number | null; // null when the antenna array cannot resolve direction
  elevationDeg: number | null;
}

export interface UwbSource {
  /** Opaque discovery token to hand to the peer out-of-band (BLE / NFC / server). */
  localToken(): Promise<string>;
  startRanging(peerId: string, peerToken: string): Promise<void>;
  stop(): Promise<void>;
  subscribe(cb: (f: UwbFix) => void): Unsubscribe;
}

export interface NfcEvent {
  t: number;
  type: 'field_enter' | 'field_exit';
  peerId: string;
  /** Optional NDEF payload, e.g. a gesture session id or an offline payment bundle. */
  payload?: string;
}

export interface NfcSource {
  subscribe(cb: (e: NfcEvent) => void): Unsubscribe;
  /** Push an NDEF record to a tapped peer (host card emulation / reader-writer mode). */
  send(peerId: string, payload: string): Promise<void>;
}

export type HapticKind = 'selection' | 'lock' | 'impact' | 'success' | 'error';

export interface Haptics {
  play(kind: HapticKind): void;
}

export interface Hardware {
  mode: 'native' | 'simulator';
  secureKeys: SecureKeyStore;
  passkeys: PasskeyProvider;
  motion: MotionSource;
  uwb: UwbSource;
  nfc: NfcSource;
  haptics: Haptics;
  /** Encrypted storage for the session and account list; the app's normal storage in the simulator. */
  secureStore: KeyValueStore | null;
  guard: GuardNativeModule;
  /** Phone-to-phone: NFC and Bluetooth, or another browser tab. Null where there is neither (use QR). */
  radio: TouchRadio | null;
  voice: Voice | null;
  place: Place;
}

/** Where the phone is, asked for only when people shake their phones together to split a bill. */
export interface Place {
  /** Null when the person said no, or location is off. */
  current(): Promise<{lat: number; lon: number} | null>;
}

/** Says a sentence with the phone's own speech engine; false when it can't speak that language. */
export interface Voice {
  speak(text: string, language: 'en' | 'am'): Promise<boolean>;
}
