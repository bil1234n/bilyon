/**
 * Wallet-side bridge for an embedded mini-app. Enforces the scopes granted to the app, allows one
 * payment prompt at a time (no prompt-spamming), and delegates the actual approval to the wallet UI, which
 * shows the server-verified intent (amount, app name) and asks for biometrics.
 */
import {METHOD_SCOPES, PROTOCOL, Method, RequestMsg, ResponseMsg, Transport} from './protocol';

export interface MiniAppManifest {
  id: string;
  name: string;
  scopes: string[];
}

export interface HostHandlers {
  getHandle(): Promise<string>;
  /** Show the intent to the user; resolve when approved & settled, reject (code USER_REJECTED) otherwise. */
  approvePayment(intentId: string, app: MiniAppManifest): Promise<void>;
  close(): void;
}

class HostError extends Error {
  constructor(public readonly code: string, message: string) {
    super(message);
  }
}

export class MiniAppHost {
  private paymentInFlight = false;
  private readonly off: () => void;

  constructor(private readonly t: Transport, readonly app: MiniAppManifest, private readonly h: HostHandlers) {
    this.off = t.onMessage(raw => {
      void this.dispatch(raw);
    });
  }

  dispose(): void {
    this.off();
  }

  private reply(msg: ResponseMsg): void {
    this.t.post(JSON.stringify(msg));
  }

  private async dispatch(raw: string): Promise<void> {
    let req: RequestMsg;
    try {
      req = JSON.parse(raw);
    } catch {
      return;
    }
    if (req.protocol !== PROTOCOL || typeof req.id !== 'string') {
      return;
    }
    try {
      const result = await this.run(req.method, req.params ?? {});
      this.reply({protocol: PROTOCOL, id: req.id, result});
    } catch (e) {
      const err = e instanceof HostError ? e : new HostError((e as {code?: string}).code ?? 'INTERNAL',
        (e as Error).message);
      this.reply({protocol: PROTOCOL, id: req.id, error: {code: err.code, message: err.message}});
    }
  }

  private async run(method: Method, params: Record<string, unknown>): Promise<unknown> {
    if (!(method in METHOD_SCOPES)) {
      throw new HostError('UNKNOWN_METHOD', `Unknown method ${String(method)}`);
    }
    const scope = METHOD_SCOPES[method];
    if (scope && !this.app.scopes.includes(scope)) {
      throw new HostError('SCOPE_DENIED', `${this.app.name} lacks the ${scope} permission`);
    }
    switch (method) {
      case 'getHandle':
        return {handle: await this.h.getHandle()};
      case 'requestPayment': {
        const intentId = params.intentId;
        if (typeof intentId !== 'string' || !/^[0-9a-f-]{36}$/.test(intentId)) {
          throw new HostError('BAD_REQUEST', 'intentId must be a UUID');
        }
        if (this.paymentInFlight) {
          throw new HostError('BUSY', 'A payment request is already open');
        }
        this.paymentInFlight = true;
        try {
          await this.h.approvePayment(intentId, this.app);
          return {status: 'APPROVED', intentId};
        } finally {
          this.paymentInFlight = false;
        }
      }
      case 'close':
        this.h.close();
        return {};
    }
  }
}
