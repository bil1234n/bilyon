import {Platform} from 'react-native';
import app from '../app.json';

/** In the browser the app talks to whoever served it; during development that is the bundle server on 8081. */
const page = Platform.OS === 'web' ? (globalThis as {location?: {origin: string; port: string}}).location : undefined;

/**
 * Development: the Android emulator reaches this computer at 10.0.2.2. A real phone on a USB cable uses localhost, after
 * `adb reverse tcp:8000 tcp:8000` (the start script does it).
 */
const constants = (Platform.OS === 'android' ? Platform.constants : {}) as {Fingerprint?: string; Model?: string};
const emulator = /generic|emulator|sdk_/i.test(`${constants.Fingerprint} ${constants.Model}`);
const developmentServer = emulator ? 'http://10.0.2.2:8000' : 'http://localhost:8000';

/**
 * Client configuration. Nothing secret lives in the app: the server holds every key that matters, and device keys are
 * generated inside the Secure Enclave / Keystore.
 */
export const config = {
  apiBaseUrl: page && page.port !== '8081' ? page.origin : __DEV__ || page ? developmentServer : app.server.production,
  /** WebAuthn origin used by the TEE simulator; must be listed in BILYON_RP_ORIGINS on the server. */
  simulatorOrigin: page?.origin ?? 'http://localhost:8081',
  /** What people hold and pay with unless they pick another currency. */
  defaultCurrency: 'ETB',
};
