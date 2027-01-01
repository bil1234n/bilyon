/**
 * Bilyon Mini-App SDK (guest side) - what a third-party mini-app imports.
 *
 *   const bilyon = createBilyonSDK(webViewTransport());
 *   const {handle} = await bilyon.getHandle();
 *   const {status} = await bilyon.requestPayment({intentId});   // intent created & signed by the app's backend
 */
import {PROTOCOL, Method, RequestMsg, ResponseMsg, Transport} from './protocol';

export class MiniAppError extends Error {
  constructor(public readonly code: string, message: string) {
    super(message);
  }
}

export interface BilyonSDK {
  getHandle(): Promise<{handle: string}>;
  requestPayment(p: {intentId: string}): Promise<{status: 'APPROVED'; intentId: string}>;
  close(): Promise<void>;
  dispose(): void;
}

export function createBilyonSDK(t: Transport, opts: {timeoutMs?: number} = {}): BilyonSDK {
  const timeoutMs = opts.timeoutMs ?? 120_000; // payments wait for a human + biometrics
  let n = 0;
  const waiting = new Map<string, {resolve: (v: unknown) => void; reject: (e: Error) => void; timer: ReturnType<typeof setTimeout>}>();
  const off = t.onMessage(raw => {
    let msg: ResponseMsg;
    try {
      msg = JSON.parse(raw);
    } catch {
      return;
    }
    if (msg.protocol !== PROTOCOL) {
      return;
    }
    const w = waiting.get(msg.id);
    if (!w) {
      return;
    }
    waiting.delete(msg.id);
    clearTimeout(w.timer);
    if (msg.error) {
      w.reject(new MiniAppError(msg.error.code, msg.error.message));
    } else {
      w.resolve(msg.result);
    }
  });

  function call<T>(method: Method, params?: Record<string, unknown>): Promise<T> {
    const id = `m${++n}-${Date.now().toString(36)}`;
    const req: RequestMsg = {protocol: PROTOCOL, id, method, params};
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        waiting.delete(id);
        reject(new MiniAppError('TIMEOUT', `${method} timed out`));
      }, timeoutMs);
      waiting.set(id, {resolve: resolve as (v: unknown) => void, reject, timer});
      t.post(JSON.stringify(req));
    });
  }

  return {
    getHandle: () => call('getHandle'),
    requestPayment: p => {
      if (!p.intentId) {
        return Promise.reject(new MiniAppError('BAD_REQUEST', 'intentId is required'));
      }
      return call('requestPayment', {intentId: p.intentId});
    },
    close: () => call('close'),
    dispose: () => {
      off();
      waiting.forEach(w => {
        clearTimeout(w.timer);
        w.reject(new MiniAppError('DISPOSED', 'SDK disposed'));
      });
      waiting.clear();
    },
  };
}
