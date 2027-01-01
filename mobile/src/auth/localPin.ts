/**
 * Checks the PIN when there is no internet (touch-to-pay offline).
 *
 * We keep HMAC(chip key, salt + PIN). The key can't leave the security chip, so copying the app's storage to a
 * computer and trying all million PINs doesn't work, and on the phone itself five wrong tries turn offline
 * payments off until the PIN has been checked by the server again.
 */
import {b64u, concat, equal, fromB64u, randomBytes, utf8} from '../lib/bytes';
import type {SecureKeyStore} from '../native/types';
import type {KeyValueStore} from '../offline/types';

interface Stored {
  salt: string;
  mac: string;
  wrong: number;
}

const ALIAS = 'local-pin';
const MAX_WRONG = 5;
const key = (userId: string): string => `bilyon.localpin.${userId}`;

export type PinCheck = 'ok' | 'locked' | 'unset' | {left: number};

export class LocalPin {
  constructor(private readonly keys: SecureKeyStore, private readonly store: KeyValueStore,
              private readonly userId: string) {}

  /** Call with a PIN the server has just accepted. */
  async remember(pin: string): Promise<void> {
    const salt = randomBytes(16);
    const mac = await this.keys.mac(ALIAS, concat(salt, utf8(pin)));
    await this.save({salt: b64u(salt), mac: b64u(mac), wrong: 0});
  }

  async isSet(): Promise<boolean> {
    return (await this.load()) !== null;
  }

  async check(pin: string): Promise<PinCheck> {
    const s = await this.load();
    if (!s) {
      return 'unset';
    }
    if (s.wrong >= MAX_WRONG) {
      return 'locked';
    }
    // Count the try before checking it: pulling the battery mid-check doesn't win a free guess.
    await this.save({...s, wrong: s.wrong + 1});
    const mac = await this.keys.mac(ALIAS, concat(fromB64u(s.salt), utf8(pin)));
    if (equal(mac, fromB64u(s.mac))) {
      await this.save({...s, wrong: 0});
      return 'ok';
    }
    return s.wrong + 1 >= MAX_WRONG ? 'locked' : {left: MAX_WRONG - s.wrong - 1};
  }

  async forget(): Promise<void> {
    await this.store.removeItem(key(this.userId));
  }

  private async load(): Promise<Stored | null> {
    const raw = await this.store.getItem(key(this.userId));
    try {
      return raw ? (JSON.parse(raw) as Stored) : null;
    } catch {
      return null;
    }
  }

  private save(s: Stored): Promise<void> {
    return this.store.setItem(key(this.userId), JSON.stringify(s));
  }
}
