export type Vec3 = [number, number, number];

export const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const norm = (a: Vec3): number => Math.hypot(a[0], a[1], a[2]);
export const scale = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];
export const add = (a: Vec3, b: Vec3): Vec3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const unit = (a: Vec3): Vec3 => {
  const n = norm(a);
  return n === 0 ? [0, 0, 0] : scale(a, 1 / n);
};

/** Constant-position 1-D Kalman filter (process noise grows with elapsed time). */
export class Kalman1D {
  private x: number | null = null;
  private p = 1;
  private lastT = 0;

  /** @param q process noise density (units²/s) @param r measurement variance (units²) */
  constructor(private readonly q = 0.02, private readonly r = 0.05 * 0.05) {}

  update(z: number, t: number): number {
    if (this.x === null) {
      this.x = z;
      this.p = this.r;
      this.lastT = t;
      return z;
    }
    const dt = Math.max(0, (t - this.lastT) / 1000);
    this.lastT = t;
    this.p += this.q * dt;
    const k = this.p / (this.p + this.r);
    this.x += k * (z - this.x);
    this.p *= 1 - k;
    return this.x;
  }

  get value(): number | null {
    return this.x;
  }

  reset(): void {
    this.x = null;
    this.p = 1;
  }
}

/** Exponential moving average for angles in degrees (averages unit vectors, so 359° and 1° give 0°). */
export class AngleEma {
  private s = 0;
  private c = 0;
  private init = false;
  constructor(private readonly alpha = 0.35) {}

  update(deg: number): number {
    const r = (deg * Math.PI) / 180;
    if (!this.init) {
      this.s = Math.sin(r);
      this.c = Math.cos(r);
      this.init = true;
    } else {
      this.s += this.alpha * (Math.sin(r) - this.s);
      this.c += this.alpha * (Math.cos(r) - this.c);
    }
    return this.value as number;
  }

  get value(): number | null {
    return this.init ? (Math.atan2(this.s, this.c) * 180) / Math.PI : null;
  }

  reset(): void {
    this.init = false;
  }
}
