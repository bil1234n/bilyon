/** Wire protocol between an embedded mini-app (guest) and the Bilyon wallet (host). JSON over postMessage. */
export const PROTOCOL = 'bilyon-miniapp/1';

export type Method = 'getHandle' | 'requestPayment' | 'close';

export const METHOD_SCOPES: Record<Method, string | null> = {
  getHandle: 'profile.handle',
  requestPayment: 'payments.request',
  close: null,
};

export interface RequestMsg {
  protocol: typeof PROTOCOL;
  id: string;
  method: Method;
  params?: Record<string, unknown>;
}

export interface ResponseMsg {
  protocol: typeof PROTOCOL;
  id: string;
  result?: unknown;
  error?: {code: string; message: string};
}

export interface Transport {
  post(msg: string): void;
  onMessage(cb: (msg: string) => void): () => void;
}

/** A connected pair of in-memory transports (in-process mini-apps and tests). A WebView transport wraps
 *  `window.ReactNativeWebView.postMessage` on the guest and `onMessage`/`injectJavaScript` on the host. */
export function transportPair(): [Transport, Transport] {
  const a = new Set<(m: string) => void>();
  const b = new Set<(m: string) => void>();
  const mk = (inbox: Set<(m: string) => void>, outbox: Set<(m: string) => void>): Transport => ({
    post: m => {
      Promise.resolve().then(() => outbox.forEach(cb => cb(m)));
    },
    onMessage: cb => {
      inbox.add(cb);
      return () => inbox.delete(cb);
    },
  });
  return [mk(a, b), mk(b, a)];
}
