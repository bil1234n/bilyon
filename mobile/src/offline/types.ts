export interface KeyValueStore {
  getItem(key: string): Promise<string | null>;
  setItem(key: string, value: string): Promise<void>;
  removeItem(key: string): Promise<void>;
}

/** What travels phone-to-phone (NFC NDEF / QR / BLE): the server-signed allowance + device-signed token. */
export interface OfflineBundle {
  allowance: string; // base64url COSE_Sign1
  token: string; // base64url COSE_Sign1
}

export class MemoryStore implements KeyValueStore {
  readonly data = new Map<string, string>();
  async getItem(k: string): Promise<string | null> {
    return this.data.get(k) ?? null;
  }
  async setItem(k: string, v: string): Promise<void> {
    this.data.set(k, v);
  }
  async removeItem(k: string): Promise<void> {
    this.data.delete(k);
  }
}

export const ALLOWANCE_TYP = 'bilyon.allowance';
export const TOKEN_TYP = 'bilyon.offline-pay';
