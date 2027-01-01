/**
 * "Proximity Grab / Drop": two phones brought together. NFC field contact is an immediate NEAR; UWB needs
 * the filtered distance ≤ enterM for `dwellMs` (rejects a passer-by). FAR uses a wider exitM (hysteresis) so
 * the state does not chatter at the boundary. Haptics fire on every transition.
 */
import type {Haptics, NfcEvent, UwbFix} from '../native/types';
import {Kalman1D} from './filters';

export interface ProximityConfig {
  enterM: number;
  exitM: number;
  dwellMs: number;
}

export const DEFAULT_PROXIMITY: ProximityConfig = {enterM: 0.15, exitM: 0.3, dwellMs: 120};

export interface ProximityEvent {
  type: 'near' | 'far';
  peerId: string;
  source: 'nfc' | 'uwb';
  distanceM: number;
  t: number;
}

export class ProximityDetector {
  readonly cfg: ProximityConfig;
  private filters = new Map<string, Kalman1D>();
  private enterSince = new Map<string, number>();
  private near = new Map<string, 'nfc' | 'uwb'>();

  constructor(private readonly emit: (e: ProximityEvent) => void, private readonly haptics?: Haptics,
              cfg: Partial<ProximityConfig> = {}) {
    this.cfg = {...DEFAULT_PROXIMITY, ...cfg};
  }

  isNear(peerId: string): boolean {
    return this.near.has(peerId);
  }

  onNfc(e: NfcEvent): void {
    if (e.type === 'field_enter' && !this.near.has(e.peerId)) {
      this.near.set(e.peerId, 'nfc');
      this.haptics?.play('lock');
      this.emit({type: 'near', peerId: e.peerId, source: 'nfc', distanceM: 0.04, t: e.t});
    } else if (e.type === 'field_exit' && this.near.get(e.peerId) === 'nfc') {
      this.near.delete(e.peerId);
      this.haptics?.play('selection');
      this.emit({type: 'far', peerId: e.peerId, source: 'nfc', distanceM: this.cfg.exitM, t: e.t});
    }
  }

  onUwb(f: UwbFix): void {
    let k = this.filters.get(f.peerId);
    if (!k) {
      k = new Kalman1D();
      this.filters.set(f.peerId, k);
    }
    const d = k.update(f.distanceM, f.t);
    const state = this.near.get(f.peerId);
    if (state === 'nfc') {
      return; // NFC contact dominates until the field drops
    }
    if (!state) {
      if (d <= this.cfg.enterM) {
        const since = this.enterSince.get(f.peerId) ?? f.t;
        this.enterSince.set(f.peerId, since);
        if (f.t - since >= this.cfg.dwellMs) {
          this.near.set(f.peerId, 'uwb');
          this.enterSince.delete(f.peerId);
          this.haptics?.play('lock');
          this.emit({type: 'near', peerId: f.peerId, source: 'uwb', distanceM: d, t: f.t});
        }
      } else {
        this.enterSince.delete(f.peerId);
      }
    } else if (d >= this.cfg.exitM) {
      this.near.delete(f.peerId);
      this.haptics?.play('selection');
      this.emit({type: 'far', peerId: f.peerId, source: 'uwb', distanceM: d, t: f.t});
    }
  }
}
