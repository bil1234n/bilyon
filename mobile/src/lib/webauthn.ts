/**
 * WebAuthn JSON shapes (Level 3 "toJSON" forms) plus a software platform authenticator that emits
 * byte-exact attestation/assertion responses. The TEE simulator uses it so onboarding and biometric
 * step-up run against the real FIDO2 Relying Party on emulators.
 */
import {p256} from '@noble/curves/p256';
import {encode} from './cbor';
import {b64u, concat, fromB64u, randomBytes, sha256, utf8} from './bytes';

export interface CreationOptionsJSON {
  rp: {id?: string; name: string};
  user: {id: string; name: string; displayName: string};
  challenge: string;
  pubKeyCredParams: {type: 'public-key'; alg: number}[];
  timeout?: number;
  excludeCredentials?: {id: string; type: 'public-key'}[];
  authenticatorSelection?: Record<string, unknown>;
  attestation?: string;
}

export interface RequestOptionsJSON {
  challenge: string;
  rpId?: string;
  timeout?: number;
  allowCredentials?: {id: string; type: 'public-key'; transports?: string[]}[];
  userVerification?: string;
}

export interface RegistrationResponseJSON {
  id: string;
  rawId: string;
  type: 'public-key';
  authenticatorAttachment?: string;
  clientExtensionResults: Record<string, unknown>;
  response: {clientDataJSON: string; attestationObject: string; transports?: string[]};
}

export interface AuthenticationResponseJSON {
  id: string;
  rawId: string;
  type: 'public-key';
  authenticatorAttachment?: string;
  clientExtensionResults: Record<string, unknown>;
  response: {clientDataJSON: string; authenticatorData: string; signature: string; userHandle?: string};
}

export class UserVerificationError extends Error {
  readonly code = 'USER_VERIFICATION_FAILED';
}

/** RN's URL polyfill lacks .hostname, so parse the origin by hand. */
function hostOf(origin: string): string {
  return origin.replace(/^[a-z][a-z0-9+.-]*:\/\//i, '').split(/[:/]/)[0] ?? '';
}

const FLAG_UP = 0x01;
const FLAG_UV = 0x04;
const FLAG_AT = 0x40;

interface StoredCredential {
  credentialId: Uint8Array;
  privateKey: Uint8Array;
  rpId: string;
  userHandle: Uint8Array;
  counter: number;
}

function u32(n: number): Uint8Array {
  return Uint8Array.of((n >>> 24) & 0xff, (n >>> 16) & 0xff, (n >>> 8) & 0xff, n & 0xff);
}

export class SoftPlatformAuthenticator {
  private creds: StoredCredential[] = [];
  /** Simulates the biometric sensor; flip to false to test "face not recognised". */
  biometricMatch = true;

  constructor(private readonly origin: string) {}

  exportState(): string {
    return JSON.stringify(this.creds.map(c => ({
      credentialId: b64u(c.credentialId), privateKey: b64u(c.privateKey), rpId: c.rpId,
      userHandle: b64u(c.userHandle), counter: c.counter,
    })));
  }

  importState(json: string): void {
    const arr = JSON.parse(json) as {credentialId: string; privateKey: string; rpId: string; userHandle: string;
      counter: number}[];
    this.creds = arr.map(c => ({credentialId: fromB64u(c.credentialId), privateKey: fromB64u(c.privateKey),
      rpId: c.rpId, userHandle: fromB64u(c.userHandle), counter: c.counter}));
  }

  private clientData(type: string, challenge: string): Uint8Array {
    return utf8(JSON.stringify({type, challenge, origin: this.origin, crossOrigin: false}));
  }

  private requireBiometric(): void {
    if (!this.biometricMatch) {
      throw new UserVerificationError('Biometric not recognised');
    }
  }

  async create(opts: CreationOptionsJSON): Promise<RegistrationResponseJSON> {
    this.requireBiometric();
    if (!opts.pubKeyCredParams.some(p => p.alg === -7)) {
      throw new Error('ES256 not offered by relying party');
    }
    const rpId = opts.rp.id ?? hostOf(this.origin);
    const privateKey = p256.utils.randomPrivateKey();
    const pub = p256.getPublicKey(privateKey, false);
    const credentialId = randomBytes(32);
    const coseKey = encode(new Map<number, number | Uint8Array>([
      [1, 2], [3, -7], [-1, 1], [-2, pub.slice(1, 33)], [-3, pub.slice(33, 65)],
    ]));
    const authData = concat(
      sha256(utf8(rpId)), Uint8Array.of(FLAG_UP | FLAG_UV | FLAG_AT), u32(0), new Uint8Array(16),
      Uint8Array.of(credentialId.length >> 8, credentialId.length & 0xff), credentialId, coseKey,
    );
    const attestationObject = encode({fmt: 'none', attStmt: {}, authData});
    this.creds.push({credentialId, privateKey, rpId, userHandle: fromB64u(opts.user.id), counter: 0});
    const id = b64u(credentialId);
    return {
      id, rawId: id, type: 'public-key', authenticatorAttachment: 'platform', clientExtensionResults: {},
      response: {clientDataJSON: b64u(this.clientData('webauthn.create', opts.challenge)),
        attestationObject: b64u(attestationObject), transports: ['internal']},
    };
  }

  async get(opts: RequestOptionsJSON): Promise<AuthenticationResponseJSON> {
    this.requireBiometric();
    const allowed = (opts.allowCredentials ?? []).map(c => c.id);
    const rpId = opts.rpId ?? hostOf(this.origin);
    const cred = this.creds.find(c => c.rpId === rpId && (allowed.length === 0 || allowed.includes(b64u(c.credentialId))));
    if (!cred) {
      throw new Error('No matching passkey on this device');
    }
    cred.counter += 1;
    const cdj = this.clientData('webauthn.get', opts.challenge);
    const authData = concat(sha256(utf8(rpId)), Uint8Array.of(FLAG_UP | FLAG_UV), u32(cred.counter));
    const der = p256.sign(sha256(concat(authData, sha256(cdj))), cred.privateKey).toDERRawBytes();
    const id = b64u(cred.credentialId);
    return {
      id, rawId: id, type: 'public-key', authenticatorAttachment: 'platform', clientExtensionResults: {},
      response: {clientDataJSON: b64u(cdj), authenticatorData: b64u(authData), signature: b64u(der),
        userHandle: b64u(cred.userHandle)},
    };
  }
}
