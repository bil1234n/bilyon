/**
 * Offline money for one account on one phone: the vault it pays from, the ledger of what it received, the queue that
 * settles both, and the signed papers it needs with no signal (our key, its own name card, the block list).
 *
 * Opens without internet as long as it has been opened with internet once.
 */
import type {BilyonApi, IdentityCard, OfflineBootstrap, StepUpAuthorizer} from '../api/client';
import {b64u, fromB64u, hex, sha256, utf8} from '../lib/bytes';
import type {Signer} from '../lib/cose';
import type {OneSignature, SecureKeyStore} from '../native/types';
import {Blocklist, ServerKey} from '../touch/identity';
import {SyncQueue} from './syncQueue';
import type {KeyValueStore, OfflineBundle} from './types';
import {OfflineVault, StoredAllowance} from './vault';
import {OfflineVerifier} from './verifier';

const KEY = 'bilyon.offline.papers.v1';
const CLOCK = 'bilyon.offline.clock.v1';
/** Fetch new papers once a day when there is signal; the cards themselves last two weeks. */
const FRESH_S = 24 * 3600;

export const offlineAlias = (userId: string): string => `offline.${hex(sha256(utf8(userId))).slice(0, 16)}`;

interface Papers extends OfflineBootstrap {
  fetchedAt: number; // server time
}

export class OfflineWallet {
  readonly vault: OfflineVault;
  readonly queue: SyncQueue;
  private verifierRef!: OfflineVerifier;
  private papers!: Papers;
  private blockedRef = Blocklist.empty();
  private refreshing: Promise<void> | null = null;

  private constructor(private readonly api: BilyonApi, private readonly keys: SecureKeyStore,
                      private readonly store: KeyValueStore, private readonly userId: string, signer: Signer,
                      private readonly clock: Clock) {
    this.vault = new OfflineVault(store, signer, clock.now);
    this.queue = new SyncQueue(store, b => api.syncOffline(b));
  }

  /** `store` must already be scoped to the account (scopedStore). */
  static async open(o: {api: BilyonApi; keys: SecureKeyStore; store: KeyValueStore; userId: string;
    nowMs?: () => number}): Promise<OfflineWallet> {
    const signer = await o.keys.getOrCreateSigner(offlineAlias(o.userId));
    const clock = await Clock.open(o.store, o.nowMs);
    const w = new OfflineWallet(o.api, o.keys, o.store, o.userId, signer, clock);
    await Promise.all([w.vault.load(), w.queue.load()]);
    const raw = await o.store.getItem(KEY);
    if (raw) {
      w.use(JSON.parse(raw) as Papers);
    } else {
      await w.refresh(true); // the very first time needs internet
    }
    return w;
  }

  private use(p: Papers): void {
    this.papers = p;
    this.verifierRef = new OfflineVerifier(this.store, this.server, p.cards.map(c => c.id).concat(this.userId),
      this.clock.now);
    try {
      this.blockedRef = Blocklist.parse(fromB64u(p.blocked), this.server);
    } catch {
      this.blockedRef = Blocklist.empty();
    }
  }

  /** New name cards, block list and limits. Quietly keeps the old ones when there is no signal. */
  refresh(force = false): Promise<void> {
    if (!force && this.papers && this.clock.now() - this.papers.fetchedAt < FRESH_S) {
      return Promise.resolve();
    }
    this.refreshing ??= (async () => {
      const b = await this.api.offlineBootstrap();
      await this.clock.sync(b.server_time);
      const p: Papers = {...b, fetchedAt: b.server_time};
      await this.store.setItem(KEY, JSON.stringify(p));
      this.use(p);
    })().finally(() => {
      this.refreshing = null;
    });
    return this.refreshing;
  }

  get verifier(): OfflineVerifier {
    return this.verifierRef;
  }

  get blocked(): Blocklist {
    return this.blockedRef;
  }

  get server(): ServerKey {
    const k = this.papers.server_key;
    return {kid: k.kid, publicKey: fromB64u(k.public_key),
      others: (k.others ?? []).map(o => ({kid: o.kid, publicKey: fromB64u(o.public_key)}))};
  }

  /** Who this phone may be paid as: its owner, and any shop whose till they run. */
  get cards(): readonly IdentityCard[] {
    return this.papers.cards;
  }

  get limits(): OfflineBootstrap['limits'] {
    return this.papers.limits;
  }

  readonly now = (): number => this.clock.now();

  available(currency = this.limits.currency): number {
    return this.vault.available(currency);
  }

  /** Set money aside for offline payments. One confirmation; the first time it also registers this phone's key. */
  async load(amount: number, currency: string, name: string, confirm: StepUpAuthorizer): Promise<StoredAllowance> {
    const signer = await this.keys.getOrCreateSigner(offlineAlias(this.userId));
    const key = b64u(signer.publicKey);
    let proof = await this.store.getItem('bilyon.offline.proof');
    if (!proof || proof.split('.')[0] !== key) {
      const sig = await signer.sign(utf8(`bilyon-key-v1\noffline\n${this.userId}\n${key}`), 'Set up offline payments');
      proof = `${key}.${b64u(sig)}`;
      await this.store.setItem('bilyon.offline.proof', proof);
    }
    const a = await this.api.loadOffline({name, public_key: key, proof: proof.split('.')[1] as string, amount, currency},
      confirm);
    const stored = await this.vault.addAllowance(a.allowance_cose);
    await this.refresh(true).catch(() => undefined); // the "already loaded" figure changed
    return stored;
  }

  /** Fingerprint / face first; the result signs one payment within a minute. `pinChecked`: this phone has neither, and
   *  LocalPin just accepted the PIN instead. */
  authorize(reason: string, pinChecked = false): Promise<OneSignature> {
    return this.keys.authorizeOnce(offlineAlias(this.userId), reason, {pinChecked});
  }

  /** Settle what was paid and received. Safe to call any time. */
  async sync(force = false): Promise<void> {
    await this.queue.flush(force);
    await this.refresh().catch(() => undefined);
  }

  async keep(bundle: OfflineBundle, role: 'payer' | 'payee', from?: string): Promise<void> {
    await this.queue.enqueue(bundle, role, from);
    void this.queue.flush().catch(() => undefined);
  }
}

/**
 * The time, corrected by the server and never allowed to run backwards: turning the phone's clock back can't bring
 * expired offline money to life.
 */
export class Clock {
  private constructor(private readonly store: KeyValueStore, private readonly nowMs: () => number,
                      private offset: number, private latest: number) {}

  static async open(store: KeyValueStore, nowMs: () => number = () => Date.now()): Promise<Clock> {
    const raw = await store.getItem(CLOCK);
    const s = raw ? (JSON.parse(raw) as {offset: number; latest: number}) : {offset: 0, latest: 0};
    return new Clock(store, nowMs, s.offset, s.latest);
  }

  readonly now = (): number => {
    const t = Math.floor(this.nowMs() / 1000) + this.offset;
    if (t > this.latest) {
      if (t - this.latest > 60) {
        void this.store.setItem(CLOCK, JSON.stringify({offset: this.offset, latest: t}));
      }
      this.latest = t;
    }
    return this.latest;
  };

  async sync(serverTime: number): Promise<void> {
    this.offset = serverTime - Math.floor(this.nowMs() / 1000);
    this.latest = serverTime; // the server's word beats what we thought, in either direction
    await this.store.setItem(CLOCK, JSON.stringify({offset: this.offset, latest: this.latest}));
  }
}
