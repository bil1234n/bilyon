/**
 * Durable deferred-sync queue. Bundles (received as payee, or minted as payer) wait here until the device is
 * online, then go to POST /v1/offline/sync in batches. Results are matched by SHA-256(token):
 *   SETTLED / DUPLICATE -> removed (DUPLICATE means the other party synced first - still success)
 *   REJECTED            -> moved to the dead-letter list with the server's reason (e.g. DOUBLE_SPEND)
 * Network failures leave everything queued and back off exponentially.
 */
import {fromB64u, hex, sha256} from '../lib/bytes';
import {KeyValueStore, OfflineBundle} from './types';

export interface SyncResult {
  token_hash: string;
  status: 'SETTLED' | 'DUPLICATE' | 'REJECTED';
  reason?: string;
  amount?: number;
  currency?: string;
}

export type SyncTransport = (bundles: OfflineBundle[]) => Promise<SyncResult[]>;

interface Entry {
  hash: string;
  bundle: OfflineBundle;
  role: 'payer' | 'payee';
  queuedAt: number;
  attempts: number;
}

interface Rejected extends Entry {
  reason: string;
}

const KEY = 'bilyon.syncq.v1';
const BATCH = 50;

export class SyncQueue {
  private pending: Entry[] = [];
  private rejected: Rejected[] = [];
  private settled: {hash: string; amount?: number; currency?: string; at?: number}[] = [];
  /** The latest payments taken, kept after they settle so the phone can still list them. */
  private taken: {hash: string; bundle: OfflineBundle; from?: string}[] = [];
  private loaded = false;
  private flushing: Promise<void> | null = null;
  failures = 0;
  nextAttemptAt = 0;

  constructor(private readonly store: KeyValueStore, private readonly transport: SyncTransport,
              private readonly now: () => number = () => Date.now()) {}

  async load(): Promise<void> {
    const raw = await this.store.getItem(KEY);
    if (raw) {
      const s = JSON.parse(raw) as {pending: Entry[]; rejected: Rejected[]; settled: SyncQueue['settled'];
        taken?: SyncQueue['taken']};
      this.pending = s.pending;
      this.rejected = s.rejected;
      this.settled = s.settled;
      this.taken = s.taken ?? [];
    }
    this.loaded = true;
  }

  private async save(): Promise<void> {
    await this.store.setItem(KEY, JSON.stringify({pending: this.pending, rejected: this.rejected,
      settled: this.settled.slice(-200), taken: this.taken.slice(-60)}));
  }

  static hashOf(b: OfflineBundle): string {
    return hex(sha256(fromB64u(b.token)));
  }

  /** `from`: who paid, if their phone showed a card we signed. */
  async enqueue(bundle: OfflineBundle, role: Entry['role'], from?: string): Promise<void> {
    if (!this.loaded) {
      await this.load();
    }
    const hash = SyncQueue.hashOf(bundle);
    if (this.pending.some(e => e.hash === hash) || this.settled.some(e => e.hash === hash)) {
      return;
    }
    this.pending.push({hash, bundle, role, queuedAt: this.now(), attempts: 0});
    if (role === 'payee' && !this.taken.some(x => x.hash === hash)) {
      this.taken.push({hash, bundle, from});
    }
    await this.save();
  }

  get size(): number {
    return this.pending.length;
  }

  get deadLetters(): readonly Rejected[] {
    return this.rejected;
  }

  received(): readonly {hash: string; bundle: OfflineBundle; from?: string}[] {
    return this.taken;
  }

  stateOf(hash: string): 'settled' | 'waiting' | 'rejected' | null {
    return this.settled.some(e => e.hash === hash) ? 'settled' : this.rejected.some(e => e.hash === hash) ? 'rejected'
      : this.pending.some(e => e.hash === hash) ? 'waiting' : null;
  }

  reasonOf(hash: string): string | undefined {
    return this.rejected.find(e => e.hash === hash)?.reason;
  }

  get settledCount(): number {
    return this.settled.length;
  }

  /** Flush once; concurrent calls share the in-flight attempt. Respects backoff unless `force`. */
  flush(force = false): Promise<void> {
    if (this.flushing) {
      return this.flushing;
    }
    this.flushing = this.doFlush(force).finally(() => {
      this.flushing = null;
    });
    return this.flushing;
  }

  private async doFlush(force: boolean): Promise<void> {
    if (!this.loaded) {
      await this.load();
    }
    if (!force && this.now() < this.nextAttemptAt) {
      return;
    }
    while (this.pending.length > 0) {
      const batch = this.pending.slice(0, BATCH);
      let results: SyncResult[];
      try {
        results = await this.transport(batch.map(e => e.bundle));
      } catch {
        batch.forEach(e => {
          e.attempts += 1;
        });
        this.failures += 1;
        this.nextAttemptAt = this.now() + Math.min(5 * 60_000, 1000 * 2 ** Math.min(this.failures, 8));
        await this.save();
        return;
      }
      this.failures = 0;
      this.nextAttemptAt = 0;
      const byHash = new Map(results.map(r => [r.token_hash, r]));
      const keep: Entry[] = [];
      for (const e of batch) {
        const r = byHash.get(e.hash);
        if (!r) {
          keep.push(e); // server did not answer for this one; retry later
        } else if (r.status === 'REJECTED') {
          this.rejected.push({...e, reason: r.reason ?? 'REJECTED'});
        } else {
          this.settled.push({hash: e.hash, amount: r.amount, currency: r.currency});
        }
      }
      this.pending = [...keep, ...this.pending.slice(batch.length)];
      await this.save();
      if (keep.length === batch.length) {
        return; // no progress; avoid a tight loop
      }
    }
  }
}
