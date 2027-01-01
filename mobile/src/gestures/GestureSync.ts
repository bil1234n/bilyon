/**
 * Client side of the gesture room protocol (see backend/apps/gestures/services.py).
 *
 * - Mirrors the server-authoritative state; events are applied strictly in `seq` order and duplicates are
 *   ignored, so replays after a reconnect are harmless.
 * - On a network drop it reconnects with exponential backoff + jitter and asks for everything after
 *   `lastSeq` (`resume`), well inside the server's reconnect grace window.
 * - Transitions requested while offline are queued and flushed after the post-reconnect snapshot, unless the
 *   room has meanwhile reached a terminal state (then they are dropped, never replayed blindly).
 * - ping/pong gives RTT and a server clock offset estimate for animation timing.
 */
export type GestureState = 'CREATED' | 'LOCKED' | 'FLICKED' | 'IN_FLIGHT' | 'CAUGHT' | 'ABORTED';
export const TERMINAL: ReadonlySet<GestureState> = new Set(['CAUGHT', 'ABORTED']);

export interface StateEvent {
  type: 'state';
  state: GestureState;
  seq: number;
  by: string;
  payload: Record<string, unknown>;
  server_ts: number;
}

export interface Snapshot {
  type: 'snapshot';
  session_id: string;
  state: GestureState;
  seq: number;
  role: 'thrower' | 'receiver' | null;
  amount: number;
  currency: string;
  receiver_id: string;
  /** The other person's phone is in the room at this moment. */
  receiver_here: boolean;
  /** Why it ended, if it was stopped. */
  reason: string | null;
  missed: StateEvent[];
}

export interface SocketLike {
  readyState: number;
  onopen: ((ev: unknown) => void) | null;
  onmessage: ((ev: {data: unknown}) => void) | null;
  onclose: ((ev: {code?: number}) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  send(data: string): void;
  close(code?: number): void;
}

export type SocketFactory = (url: string) => SocketLike;

export interface GestureSyncListener {
  onState?(e: StateEvent): void;
  onSnapshot?(s: Snapshot): void;
  onConnection?(status: 'connecting' | 'open' | 'reconnecting' | 'closed'): void;
  onPeer?(event: string, userId: string): void;
  onError?(code: string, message: string): void;
}

export interface GestureSyncOptions {
  baseWsUrl: string; // e.g. ws://10.0.2.2:8000
  sessionId: string;
  /** A one-time ticket, or how to get a new one for each (re)connection. */
  ticket: string | (() => Promise<string>);
  socketFactory?: SocketFactory;
  backoffBaseMs?: number;
  backoffMaxMs?: number;
  random?: () => number;
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (h: unknown) => void;
  now?: () => number;
}

const OPEN = 1;

export class GestureSync {
  state: GestureState = 'CREATED';
  lastSeq = 0;
  role: Snapshot['role'] = null;
  rttMs: number | null = null;
  clockOffsetMs = 0;
  readonly log: StateEvent[] = [];
  private ws: SocketLike | null = null;
  private queue: {state: GestureState; payload: Record<string, unknown>}[] = [];
  private attempts = 0;
  private closedByUser = false;
  private timer: unknown = null;
  private readonly o: Required<GestureSyncOptions>;

  constructor(opts: GestureSyncOptions, private readonly listener: GestureSyncListener = {}) {
    this.o = {
      socketFactory: url => new WebSocket(url) as unknown as SocketLike,
      backoffBaseMs: 200,
      backoffMaxMs: 5000,
      random: Math.random,
      setTimer: (fn, ms) => setTimeout(fn, ms),
      clearTimer: h => clearTimeout(h as ReturnType<typeof setTimeout>),
      now: () => Date.now(),
      ...opts,
    };
  }

  get terminal(): boolean {
    return TERMINAL.has(this.state);
  }

  get pending(): number {
    return this.queue.length;
  }

  connect(): void {
    this.closedByUser = false;
    this.listener.onConnection?.(this.attempts === 0 ? 'connecting' : 'reconnecting');
    if (typeof this.o.ticket === 'string') {
      this.open(this.o.ticket);
      return;
    }
    this.o.ticket().then(t => !this.closedByUser && this.open(t), () => !this.closedByUser && this.scheduleReconnect());
  }

  private open(ticket: string): void {
    const q = `?ticket=${encodeURIComponent(ticket)}${this.lastSeq ? `&last_seq=${this.lastSeq}` : ''}`;
    const ws = this.o.socketFactory(`${this.o.baseWsUrl}/v1/ws/gestures/${this.o.sessionId}${q}`);
    this.ws = ws;
    ws.onopen = () => {
      this.attempts = 0;
      this.listener.onConnection?.('open');
    };
    ws.onmessage = ev => this.handle(typeof ev.data === 'string' ? ev.data : String(ev.data));
    ws.onerror = () => undefined; // onclose follows
    ws.onclose = ev => {
      if (this.ws !== ws) {
        return;
      }
      this.ws = null;
      if (this.closedByUser || this.terminal || ev.code === 4403 || ev.code === 4404) {
        this.listener.onConnection?.('closed');
        return;
      }
      this.scheduleReconnect();
    };
  }

  private scheduleReconnect(): void {
    this.attempts += 1;
    const exp = Math.min(this.o.backoffMaxMs, this.o.backoffBaseMs * 2 ** (this.attempts - 1));
    const delay = exp / 2 + this.o.random() * (exp / 2); // "equal jitter"
    this.listener.onConnection?.('reconnecting');
    this.timer = this.o.setTimer(() => this.connect(), delay);
  }

  close(): void {
    this.closedByUser = true;
    if (this.timer !== null) {
      this.o.clearTimer(this.timer);
    }
    this.ws?.close(1000);
    this.ws = null;
  }

  transition(state: GestureState, payload: Record<string, unknown> = {}): void {
    if (this.terminal) {
      return;
    }
    if (this.ws && this.ws.readyState === OPEN) {
      this.ws.send(JSON.stringify({type: 'transition', state, payload}));
    } else {
      this.queue.push({state, payload});
    }
  }

  ping(): void {
    this.ws?.send(JSON.stringify({type: 'ping', t: this.o.now()}));
  }

  private apply(e: StateEvent): void {
    if (e.seq <= this.lastSeq) {
      return; // duplicate from a replay
    }
    this.lastSeq = e.seq;
    this.state = e.state;
    this.log.push(e);
    this.listener.onState?.(e);
  }

  private handle(raw: string): void {
    let msg: {type?: string; [k: string]: unknown};
    try {
      msg = JSON.parse(raw);
    } catch {
      return;
    }
    switch (msg.type) {
      case 'snapshot': {
        const s = msg as unknown as Snapshot;
        this.role = s.role;
        [...s.missed].sort((a, b) => a.seq - b.seq).forEach(e => this.apply(e));
        if (s.seq > this.lastSeq) {
          // Server log rolled over or we joined late: adopt the authoritative state.
          this.lastSeq = s.seq;
          this.state = s.state;
        } else {
          this.state = s.state;
        }
        this.listener.onSnapshot?.(s);
        if (this.lastSeq > 0 && s.missed.length === 0) {
          this.ws?.send(JSON.stringify({type: 'resume', last_seq: this.lastSeq}));
        }
        this.flush();
        break;
      }
      case 'state':
        this.apply(msg as unknown as StateEvent);
        if (this.terminal) {
          this.queue = [];
        }
        break;
      case 'pong': {
        const t0 = Number(msg.t);
        const t1 = this.o.now();
        this.rttMs = t1 - t0;
        this.clockOffsetMs = Number(msg.server_ts) - (t0 + t1) / 2;
        break;
      }
      case 'peer':
        this.listener.onPeer?.(String(msg.event), String(msg.user_id));
        break;
      case 'error':
        this.listener.onError?.(String(msg.code), String(msg.message));
        break;
      case 'superseded':
        this.closedByUser = true;
        break;
    }
  }

  private flush(): void {
    if (this.terminal) {
      this.queue = [];
      return;
    }
    const q = this.queue;
    this.queue = [];
    q.forEach(t => this.transition(t.state, t.payload));
  }
}
