/**
 * "Flick / Throw" detector.
 *
 * 1. Target lock (UWB): distance is Kalman-filtered and azimuth EMA-smoothed. The peer is LOCKED after
 *    `lockFixesRequired` consecutive fixes with d ≤ lockMaxDistanceM and |az| ≤ lockMaxAzimuthDeg; it unlocks
 *    with hysteresis (×unlockHysteresis) or when fixes go stale.
 * 2. Velocity (IMU): v_k = λ^(Δt/10ms)·v_{k-1} + a_k·Δt on gravity-free linear acceleration, with a
 *    zero-velocity update (ZUPT) after `zuptMs` of stillness to cancel integration drift.
 *    Phones without a distance chip aim by name instead (`aimAt`): the payer picked the person, and their phone
 *    has said it is ready.
 * 3. Trigger: while locked, fire once when v_flick = v·f̂ > vThreshold and the throw is aligned with the
 *    pointing axis (v·f̂ / |v| ≥ minAlignment). A cooldown prevents double-fires from the follow-through.
 */
import type {MotionSample, UwbFix} from '../native/types';
import {AngleEma, dot, Kalman1D, norm, unit, Vec3} from './filters';

export interface FlickConfig {
  lockMaxDistanceM: number;
  lockMaxAzimuthDeg: number;
  lockFixesRequired: number;
  unlockHysteresis: number;
  uwbStaleMs: number;
  vThreshold: number;
  minAlignment: number;
  leakPer10ms: number;
  zuptAccel: number;
  zuptMs: number;
  cooldownMs: number;
  forward: Vec3;
}

export const DEFAULT_FLICK: FlickConfig = {
  lockMaxDistanceM: 3.0,
  lockMaxAzimuthDeg: 20,
  lockFixesRequired: 3,
  unlockHysteresis: 1.25,
  uwbStaleMs: 600,
  vThreshold: 1.6,
  minAlignment: 0.7,
  leakPer10ms: 0.985,
  zuptAccel: 0.35,
  zuptMs: 80,
  cooldownMs: 800,
  forward: [0, 1, 0],
};

export interface LockState {
  peerId: string;
  /** Unknown when the target was picked by name. */
  distanceM: number | null;
  azimuthDeg: number | null;
}

export interface FlickEvent extends LockState {
  t: number;
  velocity: Vec3;
  speed: number;
  vForward: number;
}

export interface FlickListener {
  onLock?(s: LockState): void;
  onLockUpdate?(s: LockState): void;
  onUnlock?(peerId: string, reason: 'out_of_cone' | 'too_far' | 'stale'): void;
  onFlick?(e: FlickEvent): void;
}

export class FlickDetector {
  readonly cfg: FlickConfig;
  private dist = new Kalman1D();
  private az = new AngleEma();
  private goodFixes = 0;
  private lastFixT = -Infinity;
  private peer: string | null = null;
  private locked: LockState | null = null;
  private named = false;
  private v: Vec3 = [0, 0, 0];
  private lastSampleT: number | null = null;
  private stillSince: number | null = null;
  private lastFlickT = -Infinity;
  private fwd: Vec3;

  constructor(private readonly listener: FlickListener = {}, cfg: Partial<FlickConfig> = {}) {
    this.cfg = {...DEFAULT_FLICK, ...cfg};
    this.fwd = unit(this.cfg.forward);
  }

  get lock(): LockState | null {
    return this.locked;
  }

  get velocity(): Vec3 {
    return this.v;
  }

  /** Lock on somebody chosen by name. The lock holds until `reset`. */
  aimAt(peerId: string): void {
    this.reset();
    this.named = true;
    this.locked = {peerId, distanceM: null, azimuthDeg: null};
    this.listener.onLock?.(this.locked);
  }

  onUwb(f: UwbFix): void {
    if (this.named) {
      return;
    }
    if (this.peer !== null && f.peerId !== this.peer) {
      if (this.locked) {
        return; // stay locked on the current target; ignore other peers
      }
      this.resetTarget();
    }
    this.peer = f.peerId;
    this.lastFixT = f.t;
    const d = this.dist.update(f.distanceM, f.t);
    const a = f.azimuthDeg === null ? null : this.az.update(f.azimuthDeg);
    const c = this.cfg;
    if (!this.locked) {
      const inside = d <= c.lockMaxDistanceM && (a === null || Math.abs(a) <= c.lockMaxAzimuthDeg);
      this.goodFixes = inside ? this.goodFixes + 1 : 0;
      if (this.goodFixes >= c.lockFixesRequired) {
        this.locked = {peerId: f.peerId, distanceM: d, azimuthDeg: a};
        this.listener.onLock?.(this.locked);
      }
      return;
    }
    if (d > c.lockMaxDistanceM * c.unlockHysteresis) {
      this.unlock('too_far');
    } else if (a !== null && Math.abs(a) > c.lockMaxAzimuthDeg * c.unlockHysteresis) {
      this.unlock('out_of_cone');
    } else {
      this.locked = {peerId: f.peerId, distanceM: d, azimuthDeg: a};
      this.listener.onLockUpdate?.(this.locked);
    }
  }

  onMotion(s: MotionSample): void {
    if (this.locked && !this.named && s.t - this.lastFixT > this.cfg.uwbStaleMs) {
      this.unlock('stale');
    }
    const a: Vec3 = [s.ax, s.ay, s.az];
    if (this.lastSampleT === null) {
      this.lastSampleT = s.t;
      return;
    }
    const dtMs = Math.min(50, Math.max(0, s.t - this.lastSampleT)); // clamp gaps (dropped samples)
    this.lastSampleT = s.t;
    const leak = Math.pow(this.cfg.leakPer10ms, dtMs / 10);
    const dt = dtMs / 1000;
    this.v = [this.v[0] * leak + a[0] * dt, this.v[1] * leak + a[1] * dt, this.v[2] * leak + a[2] * dt];

    if (norm(a) < this.cfg.zuptAccel) {
      this.stillSince ??= s.t;
      if (s.t - this.stillSince >= this.cfg.zuptMs) {
        this.v = [0, 0, 0];
      }
    } else {
      this.stillSince = null;
    }

    if (!this.locked || s.t - this.lastFlickT < this.cfg.cooldownMs) {
      return;
    }
    const speed = norm(this.v);
    const vForward = dot(this.v, this.fwd);
    if (vForward > this.cfg.vThreshold && speed > 0 && vForward / speed >= this.cfg.minAlignment) {
      this.lastFlickT = s.t;
      this.listener.onFlick?.({...this.locked, t: s.t, velocity: [...this.v] as Vec3, speed, vForward});
    }
  }

  private unlock(reason: 'out_of_cone' | 'too_far' | 'stale'): void {
    const peer = this.locked?.peerId;
    this.locked = null;
    this.goodFixes = 0;
    if (peer) {
      this.listener.onUnlock?.(peer, reason);
    }
  }

  private resetTarget(): void {
    this.dist.reset();
    this.az.reset();
    this.goodFixes = 0;
    this.peer = null;
  }

  reset(): void {
    this.resetTarget();
    this.locked = null;
    this.named = false;
    this.v = [0, 0, 0];
    this.lastSampleT = null;
    this.stillSince = null;
    this.lastFlickT = -Infinity;
  }
}
