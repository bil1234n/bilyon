import {FlickDetector, FlickEvent} from '../src/gestures/flick';
import {ProximityDetector, ProximityEvent} from '../src/gestures/proximity';
import {ShakeDetector, ShakeEvent} from '../src/gestures/shake';
import {AngleEma, Kalman1D} from '../src/gestures/filters';
import {approachProfile, flickProfile, idleProfile, SensorSimulator, shakeProfile} from '../src/simulator/SensorSimulator';
import type {Haptics} from '../src/native/types';

function lockedDetector(onFlick: (e: FlickEvent) => void, az = 0) {
  const sim = new SensorSimulator();
  const det = new FlickDetector({onFlick});
  sim.uwbBus.subscribe(f => det.onUwb(f));
  sim.motionBus.subscribe(s => det.onMotion(s));
  sim.injectUwb(approachProfile({t0: 0, peerId: 'bob', fromM: 1.6, toM: 1.5, ms: 300, azimuthDeg: az}));
  return {sim, det};
}

describe('filters', () => {
  it('Kalman converges on a noisy constant and EMA wraps angles', () => {
    const k = new Kalman1D();
    const fixes = approachProfile({t0: 0, peerId: 'p', fromM: 2, toM: 2, ms: 4000, noiseM: 0.05});
    const filtered = fixes.map(f => k.update(f.distanceM, f.t));
    const rms = (xs: number[]) => Math.sqrt(xs.reduce((n, x) => n + (x - 2) ** 2, 0) / xs.length);
    const half = Math.floor(fixes.length / 2);
    expect(rms(filtered.slice(half))).toBeLessThan(0.7 * rms(fixes.slice(half).map(f => f.distanceM)));
    const e = new AngleEma(0.5);
    e.update(359);
    expect(Math.abs(e.update(1))).toBeLessThan(1);
  });
});

describe('FlickDetector', () => {
  it('locks on a UWB target inside the cone and fires on a strong aligned flick', () => {
    const flicks: FlickEvent[] = [];
    const {sim, det} = lockedDetector(e => flicks.push(e));
    expect(det.lock?.peerId).toBe('bob');
    sim.injectMotion(idleProfile({t0: 300, ms: 200}));
    sim.injectMotion(flickProfile({t0: 500, peakSpeed: 3.0}));
    expect(flicks).toHaveLength(1);
    const f = flicks[0] as FlickEvent;
    expect(f.peerId).toBe('bob');
    expect(f.vForward).toBeGreaterThan(1.6);
    expect(f.vForward / f.speed).toBeGreaterThan(0.7);
  });

  it('ignores weak flicks, sideways swipes and flicks with no target lock', () => {
    const flicks: FlickEvent[] = [];
    const {sim} = lockedDetector(e => flicks.push(e));
    sim.injectMotion(flickProfile({t0: 400, peakSpeed: 1.0}));
    sim.injectMotion(idleProfile({t0: 700, ms: 200}));
    sim.injectMotion(flickProfile({t0: 900, peakSpeed: 3.5, direction: [1, 0.2, 0]}));
    expect(flicks).toHaveLength(0);

    const loose = new FlickDetector({onFlick: e => flicks.push(e)});
    flickProfile({t0: 0, peakSpeed: 4}).forEach(s => loose.onMotion(s));
    expect(flicks).toHaveLength(0);
  });

  it('aims by name on phones without a distance chip: the lock holds, and only a real flick throws', () => {
    const flicks: FlickEvent[] = [];
    const det = new FlickDetector({onFlick: e => flicks.push(e)});
    det.aimAt('liya');
    expect(det.lock).toEqual({peerId: 'liya', distanceM: null, azimuthDeg: null});
    idleProfile({t0: 0, ms: 4000}).forEach(s => det.onMotion(s)); // standing there for a while loses nothing
    flickProfile({t0: 4000, peakSpeed: 1.0}).forEach(s => det.onMotion(s));
    idleProfile({t0: 4300, ms: 300}).forEach(s => det.onMotion(s));
    expect(flicks).toHaveLength(0);
    flickProfile({t0: 4700, peakSpeed: 2.6}).forEach(s => det.onMotion(s));
    expect(flicks).toHaveLength(1);
    expect(flicks[0]).toMatchObject({peerId: 'liya', distanceM: null});
    det.reset();
    expect(det.lock).toBeNull();
  });

  it('does not lock outside the azimuth cone and unlocks on stale fixes', () => {
    const unlocks: string[] = [];
    const sim = new SensorSimulator();
    const det = new FlickDetector({onUnlock: (_p, r) => unlocks.push(r)});
    sim.uwbBus.subscribe(f => det.onUwb(f));
    sim.injectUwb(approachProfile({t0: 0, peerId: 'x', fromM: 1, toM: 1, ms: 300, azimuthDeg: 45}));
    expect(det.lock).toBeNull();
    sim.injectUwb(approachProfile({t0: 400, peerId: 'x', fromM: 1, toM: 1, ms: 1500, azimuthDeg: 0}));
    expect(det.lock).not.toBeNull();
    det.onMotion({t: 3000, ax: 0, ay: 0, az: 0, gx: 0, gy: 0, gz: 0});
    expect(det.lock).toBeNull();
    expect(unlocks).toEqual(['stale']);
  });

  it('cooldown prevents a double fire from one throw; ZUPT kills drift', () => {
    const flicks: FlickEvent[] = [];
    const {sim, det} = lockedDetector(e => flicks.push(e));
    sim.injectMotion(flickProfile({t0: 400, peakSpeed: 3.0, durationMs: 300}));
    expect(flicks).toHaveLength(1);
    sim.injectUwb(approachProfile({t0: 700, peerId: 'bob', fromM: 1.5, toM: 1.5, ms: 400}));
    sim.injectMotion(idleProfile({t0: 701, ms: 300, noise: 0.05}));
    expect(Math.hypot(...det.velocity)).toBeLessThan(0.05);
  });
});

describe('ShakeDetector', () => {
  it('detects a vigorous shake once and reports the first-peak timestamp', () => {
    const shakes: ShakeEvent[] = [];
    const d = new ShakeDetector(e => shakes.push(e));
    idleProfile({t0: 0, ms: 300}).forEach(s => d.onMotion(s));
    shakeProfile({t0: 300, cycles: 3}).forEach(s => d.onMotion(s));
    shakeProfile({t0: 1100, cycles: 3}).forEach(s => d.onMotion(s)); // within cooldown
    expect(shakes).toHaveLength(1);
    expect((shakes[0] as ShakeEvent).t).toBeGreaterThanOrEqual(300);
    expect((shakes[0] as ShakeEvent).t).toBeLessThan(400);
  });

  it('ignores gentle motion and a single jolt', () => {
    const shakes: ShakeEvent[] = [];
    const d = new ShakeDetector(e => shakes.push(e));
    shakeProfile({t0: 0, cycles: 4, amplitude: 8}).forEach(s => d.onMotion(s));
    shakeProfile({t0: 3000, cycles: 1}).forEach(s => d.onMotion(s));
    expect(shakes).toHaveLength(0);
  });
});

describe('ProximityDetector (Grab / Drop)', () => {
  it('needs dwell inside enterM, uses hysteresis to exit, and plays haptics', () => {
    const events: ProximityEvent[] = [];
    const played: string[] = [];
    const haptics: Haptics = {play: k => played.push(k)};
    const p = new ProximityDetector(e => events.push(e), haptics);
    approachProfile({t0: 0, peerId: 'bob', fromM: 1, toM: 0.05, ms: 1000, noiseM: 0.005})
      .forEach(f => p.onUwb(f));
    approachProfile({t0: 1000, peerId: 'bob', fromM: 0.05, toM: 0.05, ms: 300, noiseM: 0.005})
      .forEach(f => p.onUwb(f));
    expect(events.map(e => e.type)).toEqual(['near']);
    approachProfile({t0: 1300, peerId: 'bob', fromM: 0.05, toM: 0.22, ms: 300, noiseM: 0}).forEach(f => p.onUwb(f));
    expect(events.map(e => e.type)).toEqual(['near']); // between enter and exit: no chatter
    approachProfile({t0: 1600, peerId: 'bob', fromM: 0.22, toM: 0.8, ms: 500, noiseM: 0}).forEach(f => p.onUwb(f));
    expect(events.map(e => e.type)).toEqual(['near', 'far']);
    expect(played).toEqual(['lock', 'selection']);
  });

  it('a quick pass-by does not trigger; NFC contact is immediate', () => {
    const events: ProximityEvent[] = [];
    const p = new ProximityDetector(e => events.push(e));
    [{t: 0, d: 0.5}, {t: 50, d: 0.1}, {t: 100, d: 0.5}].forEach(x =>
      p.onUwb({t: x.t, peerId: 'z', distanceM: x.d, azimuthDeg: 0, elevationDeg: 0}));
    expect(events).toHaveLength(0);
    p.onNfc({t: 200, type: 'field_enter', peerId: 'z'});
    expect(events[0]).toMatchObject({type: 'near', source: 'nfc'});
  });
});
