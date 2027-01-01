import {ApiError, BilyonApi} from '../src/api/client';
import {formatMinor, parseMajor} from '../src/lib/money';
import {MiniAppHost} from '../src/miniapp/host';
import {transportPair} from '../src/miniapp/protocol';
import {createBilyonSDK, MiniAppError} from '../src/miniapp/sdk';
import {TeeSimulator} from '../src/simulator/TeeSimulator';

describe('money', () => {
  it('formats integer minor units without float error', () => {
    expect(formatMinor(123456, 'USD')).toBe('$1,234.56');
    expect(formatMinor(5, 'USD')).toBe('$0.05');
    expect(formatMinor(1500, 'JPY')).toBe('¥1,500');
    expect(formatMinor(-1299050, 'KES')).toBe('-12,990.50 KES');
  });

  it('parses user input strictly', () => {
    expect(parseMajor('12.5', 'USD')).toBe(1250);
    expect(parseMajor('0.1', 'USD') + parseMajor('0.2', 'USD')).toBe(30);
    expect(parseMajor('1,000', 'JPY')).toBe(1000);
    expect(() => parseMajor('1.234', 'USD')).toThrow('at most 2');
    expect(() => parseMajor('1.5', 'JPY')).toThrow();
    expect(() => parseMajor('abc', 'USD')).toThrow();
    expect(() => parseMajor('0', 'USD')).toThrow('positive');
  });
});

describe('Mini-App SDK <-> host', () => {
  const intentId = '6f1c1a8e-3f0a-4b8e-9b3e-2f2a1c0d9e11';

  it('round-trips getHandle and requestPayment through the bridge', async () => {
    const [guestT, hostT] = transportPair();
    const approved: string[] = [];
    const host = new MiniAppHost(hostT, {id: 'a', name: 'Coffee', scopes: ['profile.handle', 'payments.request']}, {
      getHandle: async () => 'alice',
      approvePayment: async id => {
        approved.push(id);
      },
      close: () => undefined,
    });
    const sdk = createBilyonSDK(guestT);
    expect(await sdk.getHandle()).toEqual({handle: 'alice'});
    expect(await sdk.requestPayment({intentId})).toEqual({status: 'APPROVED', intentId});
    expect(approved).toEqual([intentId]);
    sdk.dispose();
    host.dispose();
  });

  it('enforces scopes, validates input, blocks concurrent prompts and surfaces user rejection', async () => {
    const [guestT, hostT] = transportPair();
    let release: (() => void) | null = null;
    const host = new MiniAppHost(hostT, {id: 'b', name: 'Game', scopes: ['payments.request']}, {
      getHandle: async () => 'alice',
      approvePayment: id => new Promise<void>((resolve, reject) => {
        if (id.startsWith('0')) {
          reject(Object.assign(new Error('User declined'), {code: 'USER_REJECTED'}));
        } else {
          release = resolve;
        }
      }),
      close: () => undefined,
    });
    const sdk = createBilyonSDK(guestT);
    await expect(sdk.getHandle()).rejects.toMatchObject({code: 'SCOPE_DENIED'});
    await expect(sdk.requestPayment({intentId: 'nope'})).rejects.toMatchObject({code: 'BAD_REQUEST'});
    const first = sdk.requestPayment({intentId});
    await new Promise<void>(r => setTimeout(r, 0));
    await expect(sdk.requestPayment({intentId})).rejects.toMatchObject({code: 'BUSY'});
    (release as unknown as () => void)();
    await expect(first).resolves.toMatchObject({status: 'APPROVED'});
    await expect(sdk.requestPayment({intentId: '0' + intentId.slice(1)})).rejects.toBeInstanceOf(MiniAppError);
    host.dispose();
    sdk.dispose();
  });

  it('times out when nobody answers', async () => {
    const [guestT] = transportPair();
    const sdk = createBilyonSDK(guestT, {timeoutMs: 10});
    await expect(sdk.getHandle()).rejects.toMatchObject({code: 'TIMEOUT'});
  });
});

describe('BilyonApi', () => {
  type Call = {url: string; method: string; headers: Record<string, string>; body?: string};

  function fakeFetch(responses: (Call: Call) => {status: number; body: unknown} | Error) {
    const calls: Call[] = [];
    const impl = async (url: string, init: {method: string; headers: Record<string, string>; body?: string}) => {
      const call = {url, ...init};
      calls.push(call);
      const r = responses(call);
      if (r instanceof Error) {
        throw r;
      }
      return {status: r.status, json: async () => r.body, text: async () => JSON.stringify(r.body)};
    };
    return {calls, impl};
  }

  it('retries network failures with the same Idempotency-Key and maps errors', async () => {
    let n = 0;
    const {calls, impl} = fakeFetch(() => (++n < 3 ? new Error('offline') : {status: 201, body: {entry_id: 'e1', to: 'bob'}}));
    const api = new BilyonApi('http://api', impl, async () => undefined);
    api.token = 'tok';
    const r = await api.transfer({to_handle: 'bob', amount: 5, currency: 'USD'}, 'key-123');
    expect(r.entry_id).toBe('e1');
    expect(calls).toHaveLength(3);
    expect(new Set(calls.map(c => c.headers['Idempotency-Key']))).toEqual(new Set(['key-123']));
    expect(calls[0]!.headers.Authorization).toBe('Bearer tok');

    const bad = new BilyonApi('http://api', fakeFetch(() => ({status: 422, body: {error: {code: 'INSUFFICIENT_FUNDS',
      message: 'no'}}})).impl, async () => undefined);
    await expect(bad.me()).rejects.toMatchObject({status: 422, code: 'INSUFFICIENT_FUNDS'});
  });

  it('withStepUp performs a biometric assertion bound to the returned intent and retries', async () => {
    const tee = new TeeSimulator('http://localhost:8081');
    await tee.authenticator.create({rp: {id: 'localhost', name: 'B'}, user: {id: 'dXNlcg', name: 'a', displayName: 'A'},
      challenge: 'Y2hhbGxlbmdl', pubKeyCredParams: [{type: 'public-key', alg: -7}]});
    const intent = {type: 'transfer', amount: 60000};
    const {calls, impl} = fakeFetch(c => {
      if (c.url.endsWith('/v1/transfers')) {
        return c.headers['X-Step-Up-Token'] === 'SUT' ? {status: 201, body: {entry_id: 'e2'}}
          : {status: 401, body: {error: {code: 'STEP_UP_REQUIRED', message: 'bio', detail: {intent}}}};
      }
      if (c.url.endsWith('/step-up/options')) {
        expect(JSON.parse(c.body!).intent).toEqual(intent);
        return {status: 200, body: {challenge_id: 'c1', public_key: {challenge: 'abc', rpId: 'localhost'}}};
      }
      return {status: 200, body: {step_up_token: 'SUT'}};
    });
    const api = new BilyonApi('http://api', impl, async () => undefined);
    const r = await api.withStepUp(tee.passkeys(), t => api.transfer({to_handle: 'b', amount: 60000, currency: 'USD'},
      'k-1', t));
    expect(r.entry_id).toBe('e2');
    expect(calls.map(c => c.url.replace('http://api', ''))).toEqual(
      ['/v1/transfers', '/v1/auth/step-up/options', '/v1/auth/step-up/verify', '/v1/transfers']);
    expect(ApiError).toBeDefined();
  });
});
