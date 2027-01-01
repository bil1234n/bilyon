import {GestureSync, SocketLike, StateEvent} from '../src/gestures/GestureSync';

class FakeSocket implements SocketLike {
  readyState = 0;
  onopen: SocketLike['onopen'] = null;
  onmessage: SocketLike['onmessage'] = null;
  onclose: SocketLike['onclose'] = null;
  onerror: SocketLike['onerror'] = null;
  sent: Record<string, unknown>[] = [];
  constructor(public url: string) {}
  open() {
    this.readyState = 1;
    this.onopen?.({});
  }
  recv(msg: object) {
    this.onmessage?.({data: JSON.stringify(msg)});
  }
  drop() {
    this.readyState = 3;
    this.onclose?.({code: 1006});
  }
  send(d: string) {
    this.sent.push(JSON.parse(d));
  }
  close() {
    this.readyState = 3;
  }
}

const ev = (seq: number, state: StateEvent['state']): StateEvent =>
  ({type: 'state', state, seq, by: 'u', payload: {}, server_ts: seq});
const snap = (state: StateEvent['state'], seq: number, missed: StateEvent[] = []) =>
  ({type: 'snapshot', session_id: 's', state, seq, role: 'receiver', amount: 1, currency: 'USD', receiver_id: 'r',
    missed});

function harness() {
  const sockets: FakeSocket[] = [];
  const timers: {fn: () => void; ms: number}[] = [];
  const states: string[] = [];
  const conn: string[] = [];
  const sync = new GestureSync({
    baseWsUrl: 'ws://x', sessionId: 's', ticket: 't', random: () => 0.5,
    socketFactory: url => {
      const s = new FakeSocket(url);
      sockets.push(s);
      return s;
    },
    setTimer: (fn, ms) => timers.push({fn, ms}),
    clearTimer: () => undefined,
  }, {onState: e => states.push(e.state), onConnection: c => conn.push(c)});
  return {sync, sockets, timers, states, conn};
}

describe('GestureSync', () => {
  it('applies events in order, ignores duplicates, and sends transitions', () => {
    const {sync, sockets, states} = harness();
    sync.connect();
    const s = sockets[0]!;
    s.open();
    s.recv(snap('CREATED', 0));
    sync.transition('LOCKED', {distance_m: 1});
    expect(s.sent.at(-1)).toEqual({type: 'transition', state: 'LOCKED', payload: {distance_m: 1}});
    s.recv(ev(1, 'LOCKED'));
    s.recv(ev(1, 'LOCKED'));
    s.recv(ev(2, 'FLICKED'));
    expect(states).toEqual(['LOCKED', 'FLICKED']);
    expect(sync.lastSeq).toBe(2);
  });

  it('reconnects with backoff after a drop mid-flight, resumes from lastSeq, and flushes queued intents', () => {
    const {sync, sockets, timers, states} = harness();
    sync.connect();
    sockets[0]!.open();
    sockets[0]!.recv(snap('LOCKED', 1, [ev(1, 'LOCKED')]));
    sockets[0]!.recv(ev(2, 'FLICKED'));
    sockets[0]!.drop();
    expect(timers).toHaveLength(1);
    expect(timers[0]!.ms).toBe(150); // equal jitter on 200ms base
    sync.transition('CAUGHT'); // user catches while offline -> queued
    expect(sync.pending).toBe(1);
    timers[0]!.fn();
    const s2 = sockets[1]!;
    expect(s2.url).toContain('last_seq=2');
    s2.open();
    s2.recv(snap('IN_FLIGHT', 3, [ev(3, 'IN_FLIGHT')]));
    expect(states).toEqual(['LOCKED', 'FLICKED', 'IN_FLIGHT']);
    expect(s2.sent).toContainEqual({type: 'transition', state: 'CAUGHT', payload: {}});
    expect(sync.pending).toBe(0);
  });

  it('drops queued intents if the room went terminal while away, and stops reconnecting', () => {
    const {sync, sockets, timers} = harness();
    sync.connect();
    sockets[0]!.open();
    sockets[0]!.recv(snap('IN_FLIGHT', 3));
    sockets[0]!.drop();
    sync.transition('CAUGHT');
    timers[0]!.fn();
    sockets[1]!.open();
    sockets[1]!.recv(snap('ABORTED', 4, [{...ev(4, 'ABORTED'), payload: {reason: 'RECEIVER_LOST'}}]));
    expect(sync.state).toBe('ABORTED');
    expect(sockets[1]!.sent.filter(m => m.type === 'transition')).toHaveLength(0);
    sockets[1]!.drop();
    expect(timers).toHaveLength(1); // no reconnect after terminal
  });

  it('backoff grows exponentially and is capped', () => {
    const {sync, sockets, timers} = harness();
    sync.connect();
    for (let i = 0; i < 8; i++) {
      sockets.at(-1)!.drop();
      timers.at(-1)!.fn();
    }
    expect(timers.map(t => t.ms)).toEqual([150, 300, 600, 1200, 2400, 3750, 3750, 3750]);
  });

  it('computes RTT and clock offset from pong', () => {
    let now = 1000;
    const sockets: FakeSocket[] = [];
    const sync = new GestureSync({baseWsUrl: 'ws://x', sessionId: 's', ticket: 't', now: () => now,
      socketFactory: u => {
        const s = new FakeSocket(u);
        sockets.push(s);
        return s;
      }});
    sync.connect();
    sockets[0]!.open();
    sync.ping();
    now = 1040;
    sockets[0]!.recv({type: 'pong', t: 1000, server_ts: 5020});
    expect(sync.rttMs).toBe(40);
    expect(sync.clockOffsetMs).toBe(4000);
  });
});
