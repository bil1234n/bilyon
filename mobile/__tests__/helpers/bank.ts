/** A stand-in for the server's offline side: signs name cards, allowances and block lists like apps/offline does. */
import type {BilyonApi, IdentityCard, OfflineBootstrap} from '../../src/api/client';
import {b64u, fromB64u, randomBytes, uuidToBytes, uuidv4} from '../../src/lib/bytes';
import {kidFor, sign1} from '../../src/lib/cose';
import type {CborValue} from '../../src/lib/cbor';
import {SyncQueue} from '../../src/offline/syncQueue';
import {MemoryStore} from '../../src/offline/types';
import {OfflineWallet} from '../../src/offline/wallet';
import {TeeSimulator} from '../../src/simulator/TeeSimulator';
import type {Signer} from '../../src/lib/cose';

export const T0 = 1_800_000_000;

export class Bank {
  readonly tee = new TeeSimulator('http://localhost');
  now = T0;
  blocked: string[] = [];
  /** Tokens handed in, by hash of the token text: only the first counts, like the real ledger. */
  readonly settled = new Map<string, number>();
  /** Which key signs, and which others phones are told to trust while it is being changed. */
  signingWith = 'server';
  alsoTrusted: string[] = [];

  signer(name = this.signingWith): Promise<Signer> {
    return this.tee.getOrCreateSigner(name, {userAuth: false});
  }

  async announced(): Promise<{kid: string; public_key: string}[]> {
    return Promise.all(this.alsoTrusted.map(async n => {
      const s = await this.signer(n);
      return {kid: s.kid, public_key: b64u(s.publicKey)};
    }));
  }

  async sign(payload: {[k: string]: CborValue}): Promise<string> {
    return b64u(await sign1(payload, await this.signer(), ''));
  }

  async card(o: {id: string; name: string; key: Uint8Array; kind?: 'person' | 'business'; verified?: boolean;
    exp?: number}): Promise<IdentityCard> {
    const exp = o.exp ?? this.now + 14 * 86400;
    const kind = o.kind ?? 'person';
    return {kind, id: o.id, name: o.name, handle: o.name.toLowerCase(), verified: o.verified ?? true, own: true,
      expires_at: new Date(exp * 1000).toISOString(),
      card: await this.sign({v: 1, typ: 'bilyon.identity', pid: uuidToBytes(o.id), knd: kind, nam: o.name,
        hdl: o.name.toLowerCase(), ver: o.verified ?? true, dpk: o.key, iat: this.now, exp})};
  }

  async blocklist(): Promise<string> {
    const ids = new Uint8Array(this.blocked.length * 8);
    this.blocked.forEach((kid, i) => ids.set(Uint8Array.from((kid.match(/../g) ?? []).slice(0, 8).map(x => parseInt(x, 16))),
      i * 8));
    return this.sign({v: 1, typ: 'bilyon.blocked', ids, iat: this.now, exp: this.now + 14 * 86400});
  }

  async allowance(userId: string, key: Uint8Array, cap: number, ttl = 3 * 86400): Promise<string> {
    return this.sign({v: 1, typ: 'bilyon.allowance', aid: randomBytes(16), uid: uuidToBytes(userId), kid: kidFor(key),
      dpk: key, ccy: 'ETB', cap, iat: this.now, exp: this.now + ttl});
  }
}

/** One phone with its own chip, storage and account. */
export class Phone {
  readonly tee = new TeeSimulator('http://localhost');
  readonly store = new MemoryStore();
  readonly id = uuidv4();
  wallet!: OfflineWallet;
  online = true;

  constructor(readonly bank: Bank, readonly name: string, private readonly o: {verified?: boolean; shop?: string} = {}) {}

  device(): Promise<Signer> {
    return this.tee.getOrCreateSigner('device', {userAuth: false});
  }

  api(): BilyonApi {
    const phone = this;
    const need = (): void => {
      if (!phone.online) {
        throw new Error('no internet');
      }
    };
    return {
      async offlineBootstrap(): Promise<OfflineBootstrap> {
        need();
        const key = (await phone.device()).publicKey;
        const s = await phone.bank.signer();
        const cards = [await phone.bank.card({id: phone.id, name: phone.name, key, verified: phone.o.verified})];
        if (phone.o.shop) {
          cards.push(await phone.bank.card({id: phone.shopId, name: phone.o.shop, key, kind: 'business'}));
        }
        return {server_key: {kid: s.kid, public_key: b64u(s.publicKey), others: await phone.bank.announced()}, server_time: phone.bank.now, cards,
          blocked: await phone.bank.blocklist(),
          limits: {currency: 'ETB', per_payment: 1_000_00, per_load: 2_000_00, total: 3_000_00, loaded: 0}};
      },
      async loadOffline(body: {public_key: string; amount: number}) {
        need();
        return {id: uuidv4(), allowance_cose: await phone.bank.allowance(phone.id, fromB64u(body.public_key), body.amount),
          cap_amount: body.amount, expires_at: ''};
      },
      async syncOffline(bundles: {allowance: string; token: string}[]) {
        need();
        return bundles.map(b => {
          const token_hash = SyncQueue.hashOf(b);
          const status = phone.bank.settled.has(token_hash) ? 'DUPLICATE' as const : 'SETTLED' as const;
          phone.bank.settled.set(token_hash, (phone.bank.settled.get(token_hash) ?? 0) + 1);
          return {token_hash, status};
        });
      },
    } as unknown as BilyonApi;
  }

  readonly shopId = uuidv4();

  async open(load = 0): Promise<this> {
    this.wallet = await OfflineWallet.open({api: this.api(), keys: this.tee, store: this.store, userId: this.id,
      nowMs: () => this.bank.now * 1000});
    if (load) {
      await this.wallet.load(load, 'ETB', 'Phone', async () => '');
    }
    return this;
  }
}
