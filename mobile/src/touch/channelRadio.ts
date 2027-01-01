/**
 * Two phones in one browser. Same protocol, same cryptography; only the radio is a BroadcastChannel between two tabs
 * or between the two phones on /app/duo, where dragging them together is the touch.
 */
import {b64u, fromB64u, uuidv4} from '../lib/bytes';
import {FramedLink, FrameResponder} from './frames';
import type {Side, TouchLink, TouchRadio} from './radio';

type Msg =
  | {k: 'who'; from: string}
  | {k: 'here'; to: string; payee: string}
  | {k: 'frame'; to: string; link: string; n: number; data: string}
  | {k: 'answer'; to: string; link: string; n: number; data: string}
  | {k: 'near'; on: boolean; side: Record<string, Side>}; // from the duo page

interface Channel {
  postMessage(m: Msg): void;
  addEventListener(type: 'message', fn: (e: {data: Msg}) => void): void;
}

const FRAME = 240;

export class ChannelRadio implements TouchRadio {
  private readonly me = uuidv4();
  private readonly handlers = new Set<(m: Msg) => void>();
  private near: boolean;
  side: Side = 'right';

  /** `phone` is which phone this page plays; `held`: a parent page says when the phones touch. */
  constructor(private readonly ch: Channel, phone: string, held: boolean) {
    this.near = !held;
    ch.addEventListener('message', e => {
      const m = e.data;
      if (m.k === 'near') {
        this.near = m.on;
        this.side = m.side[phone] ?? this.side;
      }
      this.handlers.forEach(h => h(m));
    });
  }

  private on(h: (m: Msg) => void): () => void {
    this.handlers.add(h);
    return () => this.handlers.delete(h);
  }

  async availability() {
    return {nfcAnswer: true, nfcRead: true, bluetooth: true, problem: null};
  }

  async listen(answer: (m: Uint8Array, linkId: string) => Promise<Uint8Array>, onContact?: (touching: boolean) => void):
    Promise<() => void> {
    const responder = new FrameResponder(answer);
    return this.on(m => {
      if (m.k === 'who' && this.near) {
        this.ch.postMessage({k: 'here', to: m.from, payee: this.me});
      } else if (m.k === 'frame' && m.to === this.me && this.near) {
        void responder.onFrame(m.link, fromB64u(m.data), FRAME).then(r =>
          this.ch.postMessage({k: 'answer', to: m.link, link: m.link, n: m.n, data: b64u(r)}));
      } else if (m.k === 'near') {
        onContact?.(m.on);
      }
    });
  }

  async seek(onLink: (link: TouchLink) => void): Promise<() => void> {
    let open: {id: string; alive: boolean} | null = null;
    const ask = (): void => {
      if (this.near && !open?.alive) {
        this.ch.postMessage({k: 'who', from: this.me});
      }
    };
    const off = this.on(m => {
      if (m.k === 'near') {
        if (!m.on && open) {
          open.alive = false;
        }
        ask();
      } else if (m.k === 'here' && m.to === this.me && this.near && !open?.alive) {
        const link = {id: uuidv4(), alive: true};
        open = link;
        onLink(this.link(link, m.payee));
      }
    });
    const timer = setInterval(ask, 700);
    ask();
    return () => {
      clearInterval(timer);
      off();
      if (open) {
        open.alive = false;
      }
    };
  }

  private link(state: {id: string; alive: boolean}, payee: string): TouchLink {
    let n = 0;
    return new FramedLink({
      id: state.id, medium: 'demo', frameSize: FRAME,
      get alive() {
        return state.alive;
      },
      close: () => {
        state.alive = false;
      },
      transceive: f => new Promise<Uint8Array>((resolve, reject) => {
        const mine = ++n;
        const off = this.on(m => {
          if (m.k === 'answer' && m.link === state.id && m.n === mine) {
            done();
            resolve(fromB64u(m.data));
          } else if (m.k === 'near' && !m.on) {
            done();
            reject(new Error('parted'));
          }
        });
        const timer = setTimeout(() => {
          done();
          state.alive = false;
          reject(new Error('no answer'));
        }, 3000);
        const done = (): void => {
          off();
          clearTimeout(timer);
        };
        this.ch.postMessage({k: 'frame', to: payee, link: state.id, n: mine, data: b64u(f)});
      }),
    });
  }
}

/** The demo radio, when this browser has one. `?phone=a|b` picks which phone, `?held=1` waits for the duo page. */
export function channelRadio(): ChannelRadio | null {
  const g = globalThis as unknown as {BroadcastChannel?: new (name: string) => Channel; location?: {search: string}};
  if (!g.BroadcastChannel || !g.location) {
    return null;
  }
  const q = new URLSearchParams(g.location.search);
  return new ChannelRadio(new g.BroadcastChannel('bilyon-touch'), q.get('phone') ?? 'a', q.get('held') === '1');
}
