/**
 * Trusted Execution Environment simulator: software P-256 keys behind a simulated biometric gate,
 * plus a soft FIDO2 platform authenticator. Behaviour mirrors the native modules exactly (same key
 * format, same signature format, same failure when the biometric does not match), so every flow can be
 * exercised on emulators, CI and desktop. Keys live in memory (optionally persisted to dev storage) and
 * are clearly labelled non-hardware so the app never reports simulator keys as hardware-backed.
 */
import {p256} from '@noble/curves/p256';
import {hmac} from '@noble/hashes/hmac';
import {sha256 as nobleSha256} from '@noble/hashes/sha2';
import {b64u, fromB64u, sha256} from '../lib/bytes';
import {kidFor, Signer} from '../lib/cose';
import {SoftPlatformAuthenticator, UserVerificationError} from '../lib/webauthn';
import type {KeyLevel, OneSignature, PasskeyProvider, SecureKeyStore} from '../native/types';

export interface KV {
  getItem(k: string): Promise<string | null>;
  setItem(k: string, v: string): Promise<void>;
}

export class TeeSimulator implements SecureKeyStore {
  readonly hardwareBacked = Promise.resolve(false);
  readonly authenticator: SoftPlatformAuthenticator;
  private keys = new Map<string, Uint8Array>();
  private publicKeys = new Map<string, Uint8Array>();
  /** Lets the app draw the simulated prompt; resolves when the person "touches" it, rejects on cancel. */
  onPrompt: ((reason: string) => Promise<void>) | null = null;
  /** False: a phone with no fingerprint sensor, or nobody's finger on it. The PIN takes over. */
  enrolled = true;
  /** Artificial latency of the "biometric prompt" in ms. */
  promptDelayMs = 0;
  readonly prompts: string[] = [];

  constructor(origin: string, private readonly store?: KV) {
    this.authenticator = new SoftPlatformAuthenticator(origin);
  }

  get biometricMatch(): boolean {
    return this.authenticator.biometricMatch;
  }

  set biometricMatch(v: boolean) {
    this.authenticator.biometricMatch = v;
  }

  async restore(): Promise<void> {
    if (!this.store) {
      return;
    }
    const raw = await this.store.getItem('bilyon.sim.tee');
    if (raw) {
      const s = JSON.parse(raw) as {keys: Record<string, string>; passkeys: string};
      Object.entries(s.keys).forEach(([k, v]) => this.keys.set(k, fromB64u(v)));
      this.authenticator.importState(s.passkeys);
    }
  }

  private async persist(): Promise<void> {
    if (!this.store) {
      return;
    }
    const keys: Record<string, string> = {};
    this.keys.forEach((v, k) => {
      keys[k] = b64u(v);
    });
    await this.store.setItem('bilyon.sim.tee', JSON.stringify({keys, passkeys: this.authenticator.exportState()}));
  }

  async level(): Promise<KeyLevel> {
    return 'software';
  }

  private async key(alias: string): Promise<{key: Uint8Array; publicKey: Uint8Array}> {
    let priv = this.keys.get(alias);
    if (!priv) {
      priv = p256.utils.randomPrivateKey();
      this.keys.set(alias, priv);
      await this.persist();
    }
    let publicKey = this.publicKeys.get(alias);
    if (!publicKey) {
      publicKey = p256.getPublicKey(priv, false);
      this.publicKeys.set(alias, publicKey);
    }
    return {key: priv, publicKey};
  }

  /** The simulated fingerprint / face prompt. A UI can take it over with `onPrompt` to show a sheet. */
  private async prompt(reason: string): Promise<void> {
    this.prompts.push(reason);
    if (this.onPrompt) {
      await this.onPrompt(reason);
    } else if (this.promptDelayMs) {
      await new Promise<void>(r => setTimeout(r, this.promptDelayMs));
    }
    if (!this.biometricMatch) {
      throw new UserVerificationError('Biometric not recognised');
    }
  }

  async getOrCreateSigner(alias: string, o: {userAuth?: boolean} = {}): Promise<Signer> {
    const {key, publicKey} = await this.key(alias);
    return {
      kid: kidFor(publicKey),
      publicKey,
      sign: async (message, reason) => {
        if ((o.userAuth ?? true) && this.enrolled) {
          await this.prompt(reason);
        }
        return p256.sign(sha256(message), key).toCompactRawBytes();
      },
    };
  }

  async authorizeOnce(alias: string, reason: string, o: {pinChecked?: boolean} = {}): Promise<OneSignature> {
    const {key, publicKey} = await this.key(alias);
    if (this.enrolled) {
      await this.prompt(reason);
    } else if (!o.pinChecked) {
      throw Object.assign(new Error('No fingerprint or face is set up on this phone'), {code: 'NO_BIOMETRICS'});
    }
    let left = 1;
    const until = Date.now() + 60_000;
    return {
      kid: kidFor(publicKey),
      publicKey,
      sign: async message => {
        if (left-- < 1 || Date.now() > until) {
          throw new UserVerificationError('Confirm again');
        }
        return p256.sign(sha256(message), key).toCompactRawBytes();
      },
      discard: () => {
        left = 0;
      },
    };
  }

  async mac(alias: string, message: Uint8Array): Promise<Uint8Array> {
    const {key} = await this.key(`mac.${alias}`);
    return hmac(nobleSha256, key, message);
  }

  async deleteKey(alias: string): Promise<void> {
    this.keys.delete(alias);
    this.publicKeys.delete(alias);
    await this.persist();
  }

  passkeys(): PasskeyProvider {
    return {
      create: async o => {
        const r = await this.authenticator.create(o);
        await this.persist();
        return r;
      },
      get: async o => {
        const r = await this.authenticator.get(o);
        await this.persist();
        return r;
      },
    };
  }
}
