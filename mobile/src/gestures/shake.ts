/**
 * "Shake to Split" detector: a shake is ≥ `minReversals` direction reversals of strong acceleration
 * (|a| ≥ threshold) inside `windowMs`. A reversal is a strong sample whose acceleration points against the
 * previous strong sample (dot product < 0). The event timestamp is the first strong sample, which is what the
 * server groups on (after clock-offset correction), so slow and fast shakers line up.
 */
import type {MotionSample} from '../native/types';
import {dot, norm, Vec3} from './filters';

export interface ShakeConfig {
  threshold: number;
  minReversals: number;
  windowMs: number;
  cooldownMs: number;
}

export const DEFAULT_SHAKE: ShakeConfig = {threshold: 12, minReversals: 4, windowMs: 1000, cooldownMs: 1500};

export interface ShakeEvent {
  t: number;
  detectedAt: number;
  reversals: number;
  peak: number;
}

export class ShakeDetector {
  readonly cfg: ShakeConfig;
  private start: number | null = null;
  private last: Vec3 | null = null;
  private reversals = 0;
  private peak = 0;
  private lastShake = -Infinity;

  constructor(private readonly onShake: (e: ShakeEvent) => void, cfg: Partial<ShakeConfig> = {}) {
    this.cfg = {...DEFAULT_SHAKE, ...cfg};
  }

  onMotion(s: MotionSample): void {
    if (s.t - this.lastShake < this.cfg.cooldownMs) {
      return;
    }
    if (this.start !== null && s.t - this.start > this.cfg.windowMs) {
      this.reset();
    }
    const a: Vec3 = [s.ax, s.ay, s.az];
    const m = norm(a);
    if (m < this.cfg.threshold) {
      return;
    }
    this.peak = Math.max(this.peak, m);
    if (this.start === null || this.last === null) {
      this.start = s.t;
      this.last = a;
      return;
    }
    if (dot(a, this.last) < 0) {
      this.reversals += 1;
    }
    this.last = a;
    if (this.reversals >= this.cfg.minReversals) {
      const e = {t: this.start, detectedAt: s.t, reversals: this.reversals, peak: this.peak};
      this.lastShake = s.t;
      this.reset();
      this.onShake(e);
    }
  }

  private reset(): void {
    this.start = null;
    this.last = null;
    this.reversals = 0;
    this.peak = 0;
  }
}
