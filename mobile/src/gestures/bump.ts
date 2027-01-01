/**
 * Which side of the phone was just knocked? When two phones are tapped together, each is pushed away from the point of
 * contact: a sharp, short acceleration along one screen axis. The coin then crosses the edge where they really met.
 */
import type {MotionSample} from '../native/types';
import type {Side} from '../touch/radio';

export class BumpDetector {
  private quiet = 0;
  private lastAt = -Infinity;

  /** m/s², gravity already removed by the motion module. */
  constructor(private readonly onBump: (side: Side, at: number) => void, private readonly threshold = 6) {}

  onMotion(s: MotionSample): void {
    const along = Math.max(Math.abs(s.ax), Math.abs(s.ay));
    const strong = along > this.threshold && along > Math.abs(s.az) * 0.8; // not a tap on the glass
    if (strong && this.quiet >= 3 && s.t - this.lastAt > 600) {
      this.lastAt = s.t;
      const side: Side = Math.abs(s.ax) >= Math.abs(s.ay) ? (s.ax < 0 ? 'right' : 'left') : (s.ay < 0 ? 'top' : 'bottom');
      this.onBump(side, s.t);
    }
    this.quiet = along < this.threshold / 2 ? this.quiet + 1 : 0;
  }
}
