/**
 * Sensor simulator: physically plausible IMU / UWB / NFC streams so every kinetic gesture can be driven on
 * an emulator, in Jest, or from the in-app Simulator screen. Profiles are pure functions (deterministic for
 * a given seed) and can either be injected synchronously (tests) or played back in real time (UI).
 */
import {Emitter} from './Emitter';
import type {
  MotionSample,
  MotionSource,
  NfcEvent,
  NfcSource,
  UwbFix,
  UwbSource,
} from '../native/types';

export type Vec3 = [number, number, number];

/** Mulberry32: tiny seeded PRNG so noisy profiles are reproducible. */
export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function gaussian(r: () => number): number {
  return Math.sqrt(-2 * Math.log(r() || 1e-9)) * Math.cos(2 * Math.PI * r());
}

export function idleProfile(o: {t0: number; ms: number; hz?: number; noise?: number; seed?: number}): MotionSample[] {
  const hz = o.hz ?? 100;
  const r = rng(o.seed ?? 1);
  const n = Math.round((o.ms * hz) / 1000);
  const sd = o.noise ?? 0.08;
  return Array.from({length: n}, (_, i) => ({
    t: o.t0 + (i * 1000) / hz,
    ax: gaussian(r) * sd, ay: gaussian(r) * sd, az: gaussian(r) * sd,
    gx: gaussian(r) * 0.02, gy: gaussian(r) * 0.02, gz: gaussian(r) * 0.02,
  }));
}

/**
 * A flick: acceleration a(t) = A·sin(2πt/T)·d̂ for t ∈ [0, T]. Velocity peaks at T/2 with
 * v_peak = A·T/π, so A = v_peak·π/T. A wrist snap adds pitch rotation (gx) proportional to |a|.
 */
export function flickProfile(o: {t0: number; peakSpeed: number; durationMs?: number; direction?: Vec3; hz?: number;
  noise?: number; seed?: number}): MotionSample[] {
  const hz = o.hz ?? 100;
  const T = (o.durationMs ?? 180) / 1000;
  const d = o.direction ?? [0, 1, 0.35];
  const norm = Math.hypot(...d) || 1;
  const dir: Vec3 = [d[0] / norm, d[1] / norm, d[2] / norm];
  const A = (o.peakSpeed * Math.PI) / T;
  const r = rng(o.seed ?? 7);
  const sd = o.noise ?? 0.05;
  const n = Math.max(2, Math.round(T * hz));
  const out: MotionSample[] = [];
  for (let i = 0; i <= n; i++) {
    const t = i / hz;
    const a = A * Math.sin((2 * Math.PI * t) / T);
    out.push({
      t: o.t0 + t * 1000,
      ax: a * dir[0] + gaussian(r) * sd, ay: a * dir[1] + gaussian(r) * sd, az: a * dir[2] + gaussian(r) * sd,
      gx: -Math.abs(a) * 0.12, gy: gaussian(r) * 0.05, gz: gaussian(r) * 0.05,
    });
  }
  return out;
}

/** A shake: sinusoidal acceleration along one axis, `cycles` full periods at `freqHz`. */
export function shakeProfile(o: {t0: number; freqHz?: number; cycles?: number; amplitude?: number;
  axis?: 'x' | 'y' | 'z'; hz?: number}): MotionSample[] {
  const hz = o.hz ?? 100;
  const f = o.freqHz ?? 4;
  const cycles = o.cycles ?? 3;
  const amp = o.amplitude ?? 20;
  const n = Math.round((cycles / f) * hz);
  return Array.from({length: n + 1}, (_, i) => {
    const t = i / hz;
    const a = amp * Math.sin(2 * Math.PI * f * t);
    return {
      t: o.t0 + t * 1000,
      ax: o.axis === 'x' || !o.axis ? a : 0, ay: o.axis === 'y' ? a : 0, az: o.axis === 'z' ? a : 0,
      gx: 0, gy: 0, gz: a * 0.05,
    };
  });
}

/** Linear approach/retreat between two distances, with optional ranging noise (σ ≈ 5 cm for UWB). */
export function approachProfile(o: {t0: number; peerId: string; fromM: number; toM: number; ms: number;
  azimuthDeg?: number | null; hz?: number; noiseM?: number; seed?: number}): UwbFix[] {
  const hz = o.hz ?? 20;
  const n = Math.max(1, Math.round((o.ms * hz) / 1000));
  const r = rng(o.seed ?? 3);
  return Array.from({length: n + 1}, (_, i) => ({
    t: o.t0 + (i * 1000) / hz,
    peerId: o.peerId,
    distanceM: Math.max(0, o.fromM + ((o.toM - o.fromM) * i) / n + gaussian(r) * (o.noiseM ?? 0.03)),
    azimuthDeg: o.azimuthDeg === undefined ? 0 : o.azimuthDeg,
    elevationDeg: 0,
  }));
}

type Timed = {t: number};

export class SensorSimulator {
  readonly motionBus = new Emitter<MotionSample>();
  readonly uwbBus = new Emitter<UwbFix>();
  readonly nfcBus = new Emitter<NfcEvent>();
  readonly nfcOutbox: {peerId: string; payload: string}[] = [];
  private timers: ReturnType<typeof setTimeout>[] = [];
  private clockStart = Date.now();
  motionRunning = false;

  now(): number {
    return Date.now() - this.clockStart;
  }

  /** Push samples synchronously (tests). */
  injectMotion(samples: MotionSample[]): void {
    samples.forEach(s => this.motionBus.emit(s));
  }

  injectUwb(fixes: UwbFix[]): void {
    fixes.forEach(f => this.uwbBus.emit(f));
  }

  injectNfc(e: NfcEvent): void {
    this.nfcBus.emit(e);
  }

  /** Replay a profile in real time relative to now (UI). */
  play<T extends Timed>(items: T[], bus: Emitter<T>): Promise<void> {
    if (items.length === 0) {
      return Promise.resolve();
    }
    const base = (items[0] as T).t;
    const start = this.now();
    return new Promise(resolve => {
      items.forEach((item, i) => {
        const delay = Math.max(0, item.t - base);
        this.timers.push(setTimeout(() => {
          bus.emit({...item, t: start + (item.t - base)});
          if (i === items.length - 1) {
            resolve();
          }
        }, delay));
      });
    });
  }

  cancelPlayback(): void {
    this.timers.forEach(clearTimeout);
    this.timers = [];
  }

  motion(): MotionSource {
    return {
      start: async () => {
        this.motionRunning = true;
      },
      stop: async () => {
        this.motionRunning = false;
      },
      subscribe: cb => this.motionBus.subscribe(cb),
    };
  }

  uwb(): UwbSource {
    return {
      localToken: async () => 'sim-uwb-token',
      startRanging: async () => undefined,
      stop: async () => undefined,
      subscribe: cb => this.uwbBus.subscribe(cb),
    };
  }

  nfc(): NfcSource {
    return {
      subscribe: cb => this.nfcBus.subscribe(cb),
      send: async (peerId, payload) => {
        this.nfcOutbox.push({peerId, payload});
      },
    };
  }
}
