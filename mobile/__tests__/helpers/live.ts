/** People with their own phones, against a running server (see e2e.backend.test.ts). */
import {BilyonApi, PhoneSession} from '../../src/api/client';
import {DeviceAuth} from '../../src/auth/deviceAuth';
import {TeeSimulator} from '../../src/simulator/TeeSimulator';
import type {SocketLike} from '../../src/gestures/GestureSync';
import type {StepUpAuthorizer} from '../../src/api/client';
import {watched} from './contract';

export const BASE = process.env.BILYON_E2E_URL as string;
/** An online test system never shows a code; its owner knows the one that works. */
export const CODE = process.env.BILYON_E2E_CODE ?? '';
export const PIN = '592847';
export const NodeWS = (globalThis as unknown as {WebSocket: new (url: string) => SocketLike}).WebSocket;
export const nodeFetch = (url: string, init: {method: string; headers: Record<string, string>; body?: string}) => fetch(url, init);
const SIGNALS = {rooted: false, emulator: true, debugger: false, hooked: false, screen_lock: true, biometrics: 'fingerprint'} as const;

export interface Person {
  api: BilyonApi;
  tee: TeeSimulator;
  auth: DeviceAuth;
  phone: string;
  deviceId: string;
  session: PhoneSession;
  handle: string;
  /** Confirms with the PIN, as the PIN sheet does. */
  pin: StepUpAuthorizer;
  etb(kind?: string): Promise<number>;
}

export const randomPhone = (): string => `+2519${Math.floor(10_000_000 + Math.random() * 89_999_999)}`;
let n = 0;
export const unique = (name: string): string => `${name}_${Date.now().toString(36).slice(-5)}${(n += 1)}`;

export async function join(name: string, o: {birr?: number; phone?: string} = {}): Promise<Person> {
  const handle = unique(name);
  const phone = o.phone ?? randomPhone();
  const tee = new TeeSimulator('http://localhost:8081');
  const raw = new BilyonApi(BASE, nodeFetch);
  const auth = new DeviceAuth(tee, phone);
  raw.signer = auth;
  const api = watched(raw);
  const otp = await api.phoneStart(phone);
  const v = await api.phoneVerify(otp.otp_id, otp.dev_code ?? CODE);
  const deviceId = `e2e-${handle}`;
  const session = await api.phoneRegister({ticket: v.ticket, handle, display_name: `${name} Test`, pin: PIN,
    ...(await auth.enrolFields(v.ticket, {deviceId, name: 'Test phone', platform: 'android', signals: SIGNALS}))});
  const me: Person = {api, tee, auth, phone, deviceId, session, handle,
    pin: intent => api.pinStepUp(intent, PIN),
    etb: async (kind = 'USER_WALLET') => (await api.me()).accounts.find(a => a.kind === kind && a.currency === 'ETB')?.balance ?? 0};
  if (o.birr) {
    await api.deposit('ETB', o.birr * 100);
  }
  return me;
}

export async function waitFor(cond: () => boolean | Promise<boolean>, ms = 6000): Promise<void> {
  const end = Date.now() + ms;
  while (!(await cond())) {
    if (Date.now() > end) {
      throw new Error('timed out waiting for condition');
    }
    await new Promise<void>(r => setTimeout(r, 30));
  }
}
