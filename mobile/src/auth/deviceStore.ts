/**
 * What this phone remembers for sign-in: its install id, and who has signed in here (for the "Selam, Abebe" screen).
 * Nothing in this file is secret. What proves the phone is a key inside its security chip (deviceAuth.ts); the PIN is
 * never stored anywhere on the phone.
 */
import {Platform} from 'react-native';
import {uuidv4} from '../lib/bytes';
import type {KeyValueStore} from '../offline/types';

export interface PinDevice {
  phone: string;
  device_id: string;
  user_id: string;
  display_name: string;
  handle: string;
  /** Fingerprint / face sign-in is on for this account on this phone. */
  biometrics: boolean;
}

const INSTALL = 'bilyon.install_id';
const PIN_DEVICE = 'bilyon.pin_device';
/** Every account that has been verified on this phone, so switching between them is number, then PIN. */
const KNOWN = 'bilyon.pin_devices';

export async function installId(kv: KeyValueStore): Promise<string> {
  let id = await kv.getItem(INSTALL);
  if (!id) {
    id = `${Platform.OS}-${uuidv4()}`;
    await kv.setItem(INSTALL, id);
  }
  return id;
}

export async function loadPinDevice(kv: KeyValueStore): Promise<PinDevice | null> {
  const raw = await kv.getItem(PIN_DEVICE);
  try {
    return raw ? (JSON.parse(raw) as PinDevice) : null;
  } catch {
    return null;
  }
}

async function known(kv: KeyValueStore): Promise<Record<string, PinDevice>> {
  try {
    return JSON.parse((await kv.getItem(KNOWN)) ?? '{}') as Record<string, PinDevice>;
  } catch {
    return {};
  }
}

export async function savePinDevice(kv: KeyValueStore, d: PinDevice): Promise<void> {
  await kv.setItem(PIN_DEVICE, JSON.stringify(d));
  await kv.setItem(KNOWN, JSON.stringify({...(await known(kv)), [d.phone]: d}));
}

/** Makes an account already verified on this phone the current one; null when the number is new here. */
export async function recallPinDevice(kv: KeyValueStore, phone: string): Promise<PinDevice | null> {
  const d = (await known(kv))[phone] ?? null;
  if (d) {
    await kv.setItem(PIN_DEVICE, JSON.stringify(d));
  }
  return d;
}

/** Drops one account from this phone (the server no longer trusts it, or its owner removed it). */
export async function forgetPinDevice(kv: KeyValueStore, phone?: string): Promise<void> {
  const current = await loadPinDevice(kv);
  const all = await known(kv);
  delete all[phone ?? current?.phone ?? ''];
  await kv.setItem(KNOWN, JSON.stringify(all));
  if (!phone || current?.phone === phone) {
    await kv.removeItem(PIN_DEVICE);
  }
}

export function deviceName(): string {
  if (Platform.OS === 'ios') {
    return 'iPhone';
  }
  const c = Platform.constants as {Model?: string; Brand?: string} | undefined;
  return c?.Model ? `${c.Brand ? `${c.Brand} ` : ''}${c.Model}`.trim() : 'Android phone';
}

/** "+251911234567" -> "+251 91 123 4567" (display only). */
export function formatPhone(e164: string): string {
  const m = /^\+251(\d{2})(\d{3})(\d{4})$/.exec(e164);
  return m ? `+251 ${m[1]} ${m[2]} ${m[3]}` : e164;
}

/** National input "0911234567" / "911234567" -> 9 digits "911234567" (Ethiopia), as typed on the phone screen. */
export function nationalDigits(input: string): string {
  const d = input.replace(/\D/g, '');
  return (d.startsWith('251') ? d.slice(3) : d.startsWith('0') ? d.slice(1) : d).slice(0, 9);
}

/** "911234567" -> "91 123 4567" while typing. */
export function groupNational(d: string): string {
  return [d.slice(0, 2), d.slice(2, 5), d.slice(5, 9)].filter(Boolean).join(' ');
}
