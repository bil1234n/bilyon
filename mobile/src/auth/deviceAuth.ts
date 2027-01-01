/**
 * Signs every request with this phone's own key (the server side is backend/apps/accounts/deviceproof.py).
 *
 * The key is made in the security chip when the phone joins an account and can't be copied out, so a stolen session
 * token is useless anywhere else. Writes get their own signature over method, path, body and a one-time nonce; reads
 * share one signature for two minutes so that scrolling doesn't wake the chip for each request.
 */
import {b64u, hex, randomBytes, sha256, utf8} from '../lib/bytes';
import type {Signer} from '../lib/cose';
import type {DeviceSignals, KeyLevel, SecureKeyStore} from '../native/types';

export interface EnrolFields {
  device_id: string;
  device_key: string;
  device_proof: string;
  device_name: string;
  platform: string;
  key_level: KeyLevel;
  signals: Record<string, boolean>;
}

export interface RequestSigner {
  /** Header value for one request; `body` is the exact text being sent. */
  proof(method: string, path: string, body: string, token: string | null): Promise<string>;
  /** The server told us its time (our clock is off). */
  correctClock(serverTime: number): void;
}

const READ_REUSE_S = 120;
const READS = new Set(['GET', 'HEAD']);
const hashText = (s: string): string => b64u(sha256(utf8(s)));
const tokenHash = (token: string | null): string => (token ? hashText(token) : '-');

/** One hardware key per account on this phone. */
export const deviceAlias = (account: string): string => `device.${hex(sha256(utf8(account))).slice(0, 16)}`;
export const bioAlias = (account: string): string => `bio.${hex(sha256(utf8(account))).slice(0, 16)}`;

export class DeviceAuth implements RequestSigner {
  private offset = 0;
  private read: {token: string; at: number; header: string} | null = null;

  constructor(private readonly keys: SecureKeyStore, readonly account: string,
              private readonly nowMs: () => number = () => Date.now()) {}

  private seconds(): number {
    return Math.floor(this.nowMs() / 1000) + this.offset;
  }

  signer(): Promise<Signer> {
    return this.keys.getOrCreateSigner(deviceAlias(this.account), {userAuth: false});
  }

  correctClock(serverTime: number): void {
    this.offset = serverTime - Math.floor(this.nowMs() / 1000);
    this.read = null;
  }

  async proof(method: string, path: string, body: string, token: string | null): Promise<string> {
    const t = this.seconds();
    if (READS.has(method) && token) {
      if (this.read && this.read.token === token && t - this.read.at < READ_REUSE_S && t >= this.read.at) {
        return this.read.header;
      }
      const sig = await (await this.signer()).sign(utf8(`bilyon-read-v1\n${t}\n${tokenHash(token)}`), 'Bilyon');
      const header = `r1;t=${t};s=${b64u(sig)}`;
      this.read = {token, at: t, header};
      return header;
    }
    return (await this.write(method, path, body, token, t)).header;
  }

  private async write(method: string, path: string, body: string, token: string | null, t: number):
    Promise<{header: string; nonce: string}> {
    const nonce = b64u(randomBytes(18));
    const text = ['bilyon-proof-v1', method, path, String(t), nonce, hashText(body), tokenHash(token)].join('\n');
    const sig = await (await this.signer()).sign(utf8(text), 'Bilyon');
    return {header: `v1;t=${t};n=${nonce};s=${b64u(sig)}`, nonce};
  }

  /** What a phone sends to join an account: its key, and proof that it holds the private half. */
  async enrolFields(ticket: string, info: {deviceId: string; name: string; platform: string; signals: DeviceSignals}):
    Promise<EnrolFields> {
    const signer = await this.signer();
    const key = b64u(signer.publicKey);
    const proof = await signer.sign(utf8(`bilyon-enroll-v1\n${info.deviceId}\n${key}\n${hashText(ticket)}`), 'Bilyon');
    const {rooted, emulator, debugger: dbg, hooked, screen_lock} = info.signals;
    return {device_id: info.deviceId, device_key: key, device_proof: b64u(proof), device_name: info.name,
      platform: info.platform, key_level: await this.keys.level(deviceAlias(this.account)),
      signals: {rooted, emulator, debugger: dbg, hooked, screen_lock}};
  }

  // ---------------------------------------------------------------- fingerprint / face

  /** Body and signature header for fingerprint / face sign-in. Two keys sign: the phone's, and the one that only
   *  works after a match. Both cover the same time and nonce. */
  async bioLogin(phone: string, deviceId: string, path: string): Promise<{body: string; header: string}> {
    const t = this.seconds();
    const nonce = b64u(randomBytes(18));
    const bio = await this.keys.getOrCreateSigner(bioAlias(this.account));
    const match = await bio.sign(utf8(`bilyon-bio-login-v1\n${deviceId}\n${t}\n${nonce}`), 'Sign in to Bilyon');
    const body = JSON.stringify({phone, device_id: deviceId, signature: b64u(match)});
    const text = ['bilyon-proof-v1', 'POST', path, String(t), nonce, hashText(body), '-'].join('\n');
    const sig = await (await this.signer()).sign(utf8(text), 'Bilyon');
    return {body, header: `v1;t=${t};n=${nonce};s=${b64u(sig)}`};
  }

  /** The fingerprint / face key to register, with proof of possession. Prompts once. */
  async newBioKey(userId: string): Promise<{public_key: string; proof: string}> {
    await this.keys.deleteKey(bioAlias(this.account)).catch(() => undefined);
    const signer = await this.keys.getOrCreateSigner(bioAlias(this.account));
    const key = b64u(signer.publicKey);
    const proof = await signer.sign(utf8(`bilyon-key-v1\nbio\n${userId}\n${key}`), 'Turn on fingerprint or face');
    return {public_key: key, proof: b64u(proof)};
  }

  /** Confirm one exact action. `intentHash` is the server's hash of what is being confirmed. */
  async bioConfirm(intentHash: string, reason: string): Promise<{ts: number; signature: string}> {
    const ts = this.seconds();
    const signer = await this.keys.getOrCreateSigner(bioAlias(this.account));
    const sig = await signer.sign(utf8(`bilyon-stepup-v1\n${intentHash}\n${ts}`), reason);
    return {ts, signature: b64u(sig)};
  }
}
