/**
 * Live user event stream (WS /v1/ws/events). Reconnects with exponential backoff + jitter; after every
 * (re)connect it emits `resync` so screens refetch anything they may have missed while offline. Events are
 * hints - the REST API stays the source of truth.
 */
import type {SocketLike} from '../gestures/GestureSync';

export type UserEventName = 'balance.updated' | 'transaction.posted' | 'request.received' | 'request.updated' |
  'security.event' | 'payment.prompt' | 'payment.updated' | 'merchant.payment_received' | 'notification.created' | 'kyc.updated' | 'bill.paid' |
  'invoice.received' | 'refund.received' | 'bill.pending' | 'bill.refunded' | 'dispute.updated' | 'dispute.resolved' |
  'dispute.created' | 'team.invited' | 'cashout.completed' | 'cashin.completed' | 'payout.returned' |
  'business.checked' | 'request.reminder' | 'payment.charged' | 'payment.released' | 'payout.received' | 'bulk_payout.ready' |
  'bulk_payout.done' | 'partner.invited' | 'partner.answered' | 'refund.failed' | 'wallet.topped_up' |
  'bank_transfer.paid' | 'bank_transfer.returned' | 'gesture.incoming' | 'gesture.closed' | 'resync';

export interface UserEvent {
  event: UserEventName;
  data: Record<string, unknown>;
  ts: number;
}

type Listener = (e: UserEvent) => void;

export interface EventStreamOptions {
  baseWsUrl: string;
  /** A one-time ticket, or how to get a new one for each connection. */
  ticket: string | (() => Promise<string>);
  socketFactory?: (url: string) => SocketLike;
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (h: unknown) => void;
  random?: () => number;
  /** Told at once when the connection comes or goes. */
  onStatus?: (s: 'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed') => void;
}

export class EventStream {
  private statusRef: 'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed' = 'idle';
  private ws: SocketLike | null = null;
  private listeners = new Set<Listener>();
  private attempts = 0;
  private timer: unknown = null;
  private stopped = false;
  private readonly o: Required<EventStreamOptions>;

  constructor(opts: EventStreamOptions) {
    this.o = {
      socketFactory: url => new WebSocket(url) as unknown as SocketLike,
      setTimer: (fn, ms) => setTimeout(fn, ms),
      clearTimer: h => clearTimeout(h as ReturnType<typeof setTimeout>),
      random: Math.random,
      onStatus: () => undefined,
      ...opts,
    };
  }

  get status(): 'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed' {
    return this.statusRef;
  }

  private setStatus(s: EventStream['status']): void {
    if (s !== this.statusRef) {
      this.statusRef = s;
      this.o.onStatus(s);
    }
  }

  subscribe(fn: Listener): () => void {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  }

  private emit(e: UserEvent): void {
    this.listeners.forEach(l => l(e));
  }

  start(): void {
    this.stopped = false;
    this.setStatus(this.attempts ? 'reconnecting' : 'connecting');
    if (typeof this.o.ticket === 'string') {
      this.open(this.o.ticket);
      return;
    }
    this.o.ticket().then(t => !this.stopped && this.open(t), () => !this.stopped && this.retry());
  }

  private open(ticket: string): void {
    const ws = this.o.socketFactory(`${this.o.baseWsUrl}/v1/ws/events?ticket=${encodeURIComponent(ticket)}`);
    this.ws = ws;
    ws.onopen = () => undefined;
    ws.onerror = () => undefined;
    ws.onmessage = ev => {
      let msg: {type?: string; event?: UserEventName; data?: Record<string, unknown>; ts?: number};
      try {
        msg = JSON.parse(String(ev.data));
      } catch {
        return;
      }
      if (msg.type === 'hello') {
        this.attempts = 0;
        this.setStatus('open');
        this.emit({event: 'resync', data: {}, ts: Date.now()});
      } else if (msg.type === 'event' && msg.event) {
        this.emit({event: msg.event, data: msg.data ?? {}, ts: msg.ts ?? Date.now()});
      }
    };
    ws.onclose = ev => {
      if (this.ws !== ws) {
        return;
      }
      this.ws = null;
      if (this.stopped || ev.code === 4403) {
        this.setStatus('closed');
        return;
      }
      this.retry();
    };
  }

  private retry(): void {
    this.attempts += 1;
    const exp = Math.min(30_000, 500 * 2 ** (this.attempts - 1));
    this.setStatus('reconnecting');
    this.timer = this.o.setTimer(() => this.start(), exp / 2 + this.o.random() * (exp / 2));
  }

  stop(): void {
    this.stopped = true;
    if (this.timer !== null) {
      this.o.clearTimer(this.timer);
    }
    this.ws?.close(1000);
    this.ws = null;
    this.setStatus('closed');
  }
}
