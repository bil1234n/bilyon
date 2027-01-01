/**
 * Typed REST client for the Bilyon backend.
 * - Every money-moving call carries an Idempotency-Key generated once per *user intent* and reused on retry.
 * - Transient failures (network, 5xx) are retried with backoff using the same key, so a dropped response can
 *   never double-charge.
 * - STEP_UP_REQUIRED responses are resolved by `withStepUp`: the app confirms the exact payment intent the
 *   server returned (fingerprint / face, PIN, or both for large amounts), then retries with the grant.
 * - On a phone, every request is signed by the phone's own key (`signer`, see src/auth/deviceAuth.ts).
 */
import type {DeviceAuth, EnrolFields, RequestSigner} from '../auth/deviceAuth';
import type {OfflineBundle} from '../offline/types';
import type {SyncResult} from '../offline/syncQueue';
import {uuidv4} from '../lib/bytes';
import type {
  AuthenticationResponseJSON,
  CreationOptionsJSON,
  RegistrationResponseJSON,
  RequestOptionsJSON,
} from '../lib/webauthn';
import type {PasskeyProvider} from '../native/types';

export class ApiError extends Error {
  constructor(public readonly status: number, public readonly code: string, message: string,
              public readonly detail: Record<string, unknown> = {}) {
    super(message);
  }
}

export class NetworkError extends Error {
  override readonly name = 'NetworkError';
}

export interface Account {
  id: string;
  kind: string;
  currency: string;
  balance: number;
  minor_units: number;
}

export interface Me {
  user: {id: string; handle: string; display_name: string; created_at?: string; phone?: string | null;
    has_pin?: boolean; always_confirm?: boolean; kyc_level?: number; frozen?: boolean; frozen_by_me?: boolean;
    sms_receipts?: boolean; is_agent?: boolean};
  accounts: Account[];
}

/** `need: 'all'`: a large amount wants fingerprint / face *and* the PIN. `hash` is what gets signed. */
export interface StepUpAsk {
  need: 'any' | 'all';
  hash: string;
}

/** Confirms one payment intent and returns a short-lived step-up grant (biometrics, PIN sheet, or both). */
/** Something to confirm, as the server describes it. */
export interface ToConfirm {
  intent: Record<string, unknown>;
  intent_hash: string;
  methods: string[];
  need: 'any' | 'all';
}

/** Somebody across the table is about to throw me money. */
export interface IncomingThrow {
  session_id: string;
  from: string;
  name: string;
  verified: boolean;
  amount: number;
  currency: string;
}

export type StepUpAuthorizer = (intent: Record<string, unknown>, methods: string[], ask?: StepUpAsk) => Promise<string>;

export interface Quote {
  id: string;
  sell_currency: string;
  buy_currency: string;
  sell_amount: number;
  buy_amount: number;
  fee_amount: number;
  fee_bps: number;
  mid_rate: string;
  status: string;
  expires_at: string;
}

export interface DirectoryEntry {
  user_id: string;
  handle: string;
  display_name: string;
  /** Their name was checked against an ID. */
  verified?: boolean;
  device_keys: {kid: string; alg: string; public_key: string}[];
  passkeys: {credential_id: string; backed_up: boolean}[];
  social: {platform: string; handle: string; proof_url: string | null}[];
}

export interface Session {
  user: {id: string; handle: string; display_name: string; phone?: string | null};
  session_token: string;
}

export interface OtpStart {
  otp_id: string;
  phone: string;
  masked_phone: string;
  expires_in: number;
  resend_after: number;
  /** Your own computer shows the code; an online test system says that no SMS comes and its test code is needed. */
  dev_code?: string;
  test_code?: boolean;
}

export interface OtpVerified {
  ticket: string;
  phone: string;
  purpose: string;
  account_exists: boolean;
  user: {display_name: string; handle: string} | null;
}

/** This phone, as the server knows it. Nothing here is secret: the key that proves it stays in the phone's chip. */
export interface DeviceCredential {
  id: string;
  device_id: string;
  biometrics?: boolean;
}

/** Shown on the PIN screen before signing in: things done to the account from another phone. */
export interface DeviceStatus {
  frozen: boolean;
  biometrics: boolean;
  pin_reset_elsewhere: string | null;
  new_phone: {name: string; at: string} | null;
}

export interface IdentityCard {
  kind: 'person' | 'business';
  id: string;
  name: string;
  handle: string;
  verified: boolean;
  /** Paying this would be paying yourself (your wallet, or a shop you own). */
  own: boolean;
  card: string;
  expires_at: string;
}

/** What a phone keeps so it can pay and be paid with no signal. */
export interface OfflineBootstrap {
  server_key: {kid: string; public_key: string; others?: {kid: string; public_key: string}[]};
  server_time: number;
  cards: IdentityCard[];
  blocked: string;
  limits: {currency: string; per_payment: number; per_load: number; total: number; loaded: number};
}

export interface WebLoginInfo {
  id: string;
  browser: string;
  ip: string | null;
  numbers: number[];
}

export interface PhoneSession extends Session {
  device?: DeviceCredential;
}

export interface AuthSessionItem {
  id: string;
  method: string;
  ip: string | null;
  user_agent: string;
  device: {id: string; name: string; platform: string} | null;
  created_at: string;
  last_seen_at: string | null;
  current: boolean;
}

export interface TrustedDeviceItem {
  id: string;
  name: string;
  platform: string;
  key_level?: string;
  biometrics?: boolean;
  /** The phone that is asking. */
  current?: boolean;
  created_at: string;
  last_used_at: string | null;
}

export interface MerchantPublic {
  id: string;
  name: string;
  short_code: string;
  category: string;
  verified: boolean;
}

export interface MerchantPayment {
  id: string;
  tx_ref: string;
  ref_id: string;
  /** authorized: the money is set aside and the shop charges it later. */
  status: 'pending' | 'authorized' | 'succeeded' | 'failed' | 'cancelled' | 'expired';
  amount: number;
  currency: string;
  capture: 'automatic' | 'manual';
  authorized_amount: number | null;
  capture_before: string | null;
  /** Where the money came from. */
  method: 'bilyon' | 'telebirr' | 'mpesa' | 'card';
  payer: string | null;
  shares: {partner: string; business: string; amount: number; returned: number}[];
  fee: number;
  net: number;
  amount_refunded: number;
  refundable: number;
  channel: 'checkout' | 'push' | 'buy_goods' | 'link' | 'invoice' | 'subscription' | 'touch' | 'guest';
  customer: {handle: string; name: string; phone: string | null} | null;
  title: string;
  description: string;
  metadata: Record<string, unknown>;
  failure_reason: string | null;
  merchant: MerchantPublic;
  created_at: string;
  paid_at: string | null;
  expires_at: string;
  checkout_url: string;
  deep_link: string;
  entry_id: string | null;
}

export interface MerchantDashboard {
  merchant: MerchantPublic & {fee_bps: number; status: string; created_at: string; qr_payload: string};
  currency: string;
  balances: {currency: string; balance: number}[];
  today: {count: number; volume: number; fees: number};
  last_7_days: {date: string; volume: number; count: number}[];
  refunded_7d: number;
  customers_7d: number;
  pending: number;
  /** Payments whose money is set aside, waiting for the shop to charge it. */
  to_charge: number;
  /** Lists of people to pay that the owner still has to approve. */
  lists_to_approve: number;
}

/** Many people paid at once, such as salaries. Prepared on the web, approved here. */
export interface BulkPayout {
  id: string;
  title: string;
  business: string;
  status: 'checking' | 'ready' | 'sending' | 'done' | 'cancelled';
  currency: string;
  count: number;
  amount: number;
  fees: number;
  problems: number;
  /** Rows whose name doesn't match the account it goes to. */
  different: number;
  paid: number;
  failed: number;
  created_by: string | null;
  source: string;
  created_at: string;
  approved_at: string | null;
  finished_at: string | null;
}

export interface BulkPayoutItem {
  id: number;
  name: string;
  bank: string;
  bank_name: string;
  account_last4: string;
  amount: number;
  fee: number;
  note: string;
  status: 'checking' | 'ready' | 'problem' | 'queued' | 'sent' | 'paid' | 'failed';
  match: 'same' | 'close' | 'different' | null;
  found: string | null;
  reason: string | null;
}

export interface BusinessItem {
  id: string;
  name: string;
  short_code: string;
  role: string;
  role_label: string;
  verified: boolean;
  can: string[];
}

/** The trade licence behind a shop's green tick. */
export interface BusinessCheck {
  verified: boolean;
  name: string;
  status: 'pending' | 'approved' | 'rejected' | null;
  legal_name: string;
  tax_id: string;
  licence_number: string;
  reason: string | null;
  submitted_at: string | null;
}

/** My own settings for paying on somebody else's phone. */
export interface GuestPaySettings {
  enabled: boolean;
  locked: boolean;
  per_payment: number;
  per_day: number;
  face: boolean;
  face_available: boolean;
  max_per_payment: number;
  max_per_day: number;
  currency: string;
  recent?: {id: string; payment_id: string; ref_id: string; merchant: string; amount: number; currency: string;
    proof: string; paid_at: string}[];
}

export interface GuestPayment {
  id: string;
  status: 'started' | 'paid' | 'failed';
  amount: number;
  currency: string;
  title: string;
  merchant: MerchantPublic;
  expires_at: string;
  checked: boolean;
  payment: MerchantPayment | null;
}

export interface GuestStart extends GuestPayment {
  seal_key: string;
  seal_cert: string;
  checks: ('face' | 'sms')[];
}

/** `url`: open it in the browser. `simulated`: the sandbox has no camera, the app shows a stand-in. */
export interface IdentityStart {
  id: string;
  url: string | null;
  simulated: boolean;
}

export interface ApiKeyItem {
  id: string;
  kind: 'secret' | 'publishable';
  prefix: string;
  last4: string;
  created_at: string;
  last_used_at: string | null;
  revoked: boolean;
  key?: string;
}

export interface WebhookItem {
  id: string;
  url: string;
  events: string[];
  active: boolean;
  created_at: string;
  secret_hint: string;
  secret?: string;
}

/** A way to bring money in from outside. `locked`: why this person can't use it yet. */
export interface TopUpWay {
  code: 'telebirr' | 'mpesa' | 'card';
  name: string;
  hint: string;
  needs_phone: boolean;
  /** M-PESA: this person's own number is on that network, so there's nothing to type. */
  own_number: boolean;
  fee_bps: number;
  test: boolean;
  locked: string | null;
}

export interface TopUp {
  id: string;
  method: TopUpWay['code'];
  name: string;
  status: 'waiting' | 'paid' | 'failed' | 'returned';
  amount: number;
  fee: number;
  total: number;
  currency: string;
  action: {type: 'redirect'; url: string} | {type: 'phone'; phone: string} | null;
  reason: string | null;
  entry_id: string | null;
  created_at: string;
}

export interface Bank {
  code: string;
  name: string;
  kind: 'bank' | 'wallet';
  label: string;
}

/** An account somebody can be paid at, with the name the bank gave for it. */
export interface BankPayee {
  bank: string;
  bank_name: string;
  account_number: string;
  account_name: string;
}

export interface BankTransferItem {
  id: string;
  number: string;
  bank: string;
  bank_name: string;
  account_last4: string;
  account_name: string;
  amount: number;
  fee: number;
  currency: string;
  note: string;
  status: 'on_the_way' | 'paid' | 'returned';
  reason: string | null;
  entry_id: string;
  created_at: string;
  finished_at: string | null;
}

export interface Biller {
  code: string;
  name: string;
  category: 'electricity' | 'water' | 'airtime' | 'tv' | 'internet';
  kind: 'prepaid' | 'postpaid';
  account_label: string;
  min_amount: number;
  max_amount: number;
  presets: number[];
  currency: string;
}

export interface BillLookup {
  biller: string;
  account_number: string;
  account_name: string;
  amount_due?: number;
  due_date?: string;
}

export interface BillPaymentItem {
  id: string;
  biller: string;
  biller_name: string;
  category: string;
  account_number: string;
  account_name: string;
  amount: number;
  currency: string;
  status: string;
  receipt_no: string;
  token: string | null;
  units: string | null;
  failure_reason?: string | null;
  resolved_at?: string | null;
  created_at: string;
}

/** A payment I made to a business (for receipts and disputes). */
export interface MerchantPaymentItem {
  id: string;
  ref_id: string;
  merchant: string;
  title: string;
  amount: number;
  amount_refunded: number;
  currency: string;
  paid_at: string | null;
  disputable: boolean;
  dispute: {id: string; status: DisputeStatus} | null;
}

export type DisputeStatus = 'needs_response' | 'under_review' | 'won' | 'lost' | 'withdrawn';

export interface DisputeItem {
  id: string;
  number: string;
  status: DisputeStatus;
  amount: number;
  currency: string;
  reason: string;
  reason_label: string;
  customer_note: string;
  merchant_response: string | null;
  respond_by: string;
  responded_at: string | null;
  resolution_note: string | null;
  created_at: string;
  resolved_at: string | null;
  payment: {id: string; ref_id: string; amount: number; title: string; paid_at: string | null};
  merchant: {name: string; short_code: string};
}

export interface WithdrawalItem {
  id: string;
  amount: number;
  fee: number;
  total: number;
  currency: string;
  status: 'active' | 'redeemed' | 'expired' | 'cancelled';
  expires_at: string;
  code: string | null;
  agent: {name: string; code: string} | null;
  created_at: string;
  closed_at: string | null;
}

export interface AgentTx {
  id: number;
  kind: 'cash_in' | 'cash_out' | 'float_topup';
  amount: number;
  commission: number;
  currency: string;
  customer: string | null;
  created_at: string;
}

export interface AgentMe {
  id: string;
  code: string;
  name: string;
  location: string;
  status: string;
  float: number;
  currency: string;
  today: {cash_in: number; cash_out: number; commission: number; count: number};
  commission_total: number;
  recent: AgentTx[];
}

/** Same formula as the server (fee_rules from GET /v1/cashout), for showing the fee before confirming. */
export function cashoutFee(amount: number, r: {bps: number; min: number; max: number}): number {
  return Math.max(r.min, Math.min(r.max, Math.floor(amount * r.bps / 10_000)));
}

export interface LinkPreview {
  id: string;
  amount: number;
  currency: string;
  memo: string;
  status: string;
  expires_at: string;
  creator?: {handle: string; display_name: string};
}

export interface SavedBillerItem {
  id: string;
  biller: string;
  biller_name: string;
  category: string;
  account_number: string;
  nickname: string;
}

export interface NotificationItem {
  id: string;
  kind: string;
  title: string;
  body: string;
  data: Record<string, unknown>;
  read: boolean;
  created_at: string;
}

export interface KycStatus {
  level: number;
  level_name: string;
  limits: {single: number; daily: number};
  levels: {level: number; name: string; single: number; daily: number; requires: string[]}[];
  pending: {id: string; level: number; submitted_at: string} | null;
  last_decision: {status: string; level: number; reason: string | null; at: string | null} | null;
  frozen: boolean;
}

export interface PlanItem {
  id: string;
  name: string;
  description: string;
  amount: number;
  currency: string;
  interval: string;
  interval_count: number;
  every: string;
  trial_days: number;
  active: boolean;
  merchant: MerchantPublic;
}

export interface SubscriptionItem {
  id: string;
  status: 'trialing' | 'active' | 'past_due' | 'canceled';
  plan: PlanItem;
  current_period_end: string;
  cancel_at_period_end: boolean;
  failed_attempts: number;
  next_retry_at: string | null;
  canceled_at: string | null;
  created_at: string;
}

export interface PaymentLinkItem {
  id: string;
  slug: string;
  title: string;
  description: string;
  amount: number | null;
  min_amount: number | null;
  currency: string;
  active: boolean;
  max_payments: number | null;
  payments_count: number;
  merchant: MerchantPublic;
}

export interface InvoiceItem {
  id: string;
  number: string;
  status: 'open' | 'paid' | 'void' | 'uncollectible' | 'draft';
  overdue: boolean;
  customer_name: string;
  currency: string;
  items: {description: string; quantity: number; unit_amount: number; amount: number}[];
  subtotal: number;
  tax_bps: number;
  tax: number;
  total: number;
  memo: string;
  due_date: string;
  merchant: MerchantPublic;
  paid_at: string | null;
}

export interface DeliveryItem {
  id: number;
  event_id: string;
  event_type: string;
  kind: 'webhook' | 'callback';
  url: string;
  status: 'pending' | 'succeeded' | 'failed';
  attempts: number;
  last_status_code: number | null;
  last_error: string | null;
  last_duration_ms: number | null;
  next_attempt_at: string | null;
  created_at: string;
}


export interface Counterparty {
  user_id?: string;
  handle: string;
  display_name: string;
  merchant?: boolean;
  biller?: boolean;
  agent?: boolean;
  bank?: boolean;
  /** A shop inside the app. */
  app?: boolean;
}

export interface HistoryItem {
  id: number;
  entry_id: string;
  kind: string;
  account_kind: string;
  amount: number;
  currency: string;
  direction: 'in' | 'out';
  counterparty: Counterparty | null;
  created_at: string;
  meta: Record<string, unknown>;
}

export interface TransactionDetail {
  entry_id: string;
  kind: string;
  created_at: string;
  counterparty: Counterparty | null;
  meta: Record<string, unknown>;
  /** A transfer to a bank leaves the wallet before it arrives. */
  progress: 'done' | 'on_the_way' | 'returned';
  legs: {account_kind: string; amount: number; currency: string}[];
}

export interface SplitGroup {
  id: string;
  status: 'OPEN' | 'CLOSED' | 'CANCELLED';
  payer: string | null;
  total_amount: number | null;
  currency: string | null;
  members: {handle: string; name: string; share_amount: number | null; paid: boolean}[];
}

export interface SplitBill {
  id: string;
  total_amount: number;
  currency: string;
  memo: string;
  created_at: string;
  /** What the others were asked for, and how much of it has arrived. */
  asked: number;
  collected: number;
  own_share: number;
  settled: boolean;
  can_remind_at: string | null;
  people: {request_id: string; handle: string; name: string; amount: number;
    status: 'waiting' | 'paid' | 'declined' | 'removed' | 'expired'}[];
}

export interface PaymentRequestItem {
  id: string;
  direction: 'incoming' | 'outgoing';
  counterparty: Counterparty;
  amount: number;
  currency: string;
  memo: string;
  status: 'PENDING' | 'PAID' | 'DECLINED' | 'CANCELLED' | 'EXPIRED';
  expires_at: string;
  created_at: string;
  entry_id: string | null;
}

export interface Limits {
  currency: string;
  single_max: number;
  daily_limit: number;
  daily_used: number;
  daily_remaining: number;
  hourly_count: number;
  hourly_max: number;
  cooling_off_until?: string | null;
}

export interface SecurityEventItem {
  id: number;
  kind: string;
  ip: string | null;
  user_agent: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface Passkey {
  id: string;
  credential_id: string;
  aaguid: string;
  backed_up: boolean;
  created_at: string;
  last_used_at: string | null;
}

export interface Device {
  id: string;
  name: string;
  kid: string;
  status: string;
  public_key: string;
}

type FetchLike = (url: string, init: {method: string; headers: Record<string, string>; body?: string}) =>
  Promise<{status: number; json(): Promise<unknown>; text(): Promise<string>}>;

export interface RequestOpts {
  idempotencyKey?: string;
  stepUpToken?: string;
  retries?: number;
  /** Act for this shop (staff tills). Leave out for your own business. */
  business?: string;
  /** Already serialised and signed elsewhere (fingerprint sign-in signs with two keys at once). */
  signed?: {body: string; header: string};
  /** Goes out as this phone, not as the signed-in person: what the lock screen asks before anybody has proved
   *  who they are. */
  asPhone?: boolean;
}

export class BilyonApi {
  token: string | null = null;
  /** Set while this phone acts for an account: signs every request with the phone's key. */
  signer: RequestSigner | null = null;

  constructor(public baseUrl: string, private readonly fetchImpl: FetchLike = (u, i) => fetch(u, i),
              private readonly sleep: (ms: number) => Promise<void> = ms => new Promise(r => setTimeout(r, ms))) {}

  get wsBase(): string {
    return this.baseUrl.replace(/^http/, 'ws');
  }

  async request<T>(method: string, path: string, body?: unknown, o: RequestOpts = {}): Promise<T> {
    const headers: Record<string, string> = {'Content-Type': 'application/json', Accept: 'application/json'};
    const token = o.asPhone ? null : this.token;
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    if (o.idempotencyKey) {
      headers['Idempotency-Key'] = o.idempotencyKey;
    }
    if (o.stepUpToken) {
      headers['X-Step-Up-Token'] = o.stepUpToken;
    }
    if (o.business) {
      headers['Bilyon-Business'] = o.business;
    }
    const text = o.signed?.body ?? (body === undefined ? undefined : JSON.stringify(body));
    const prefix = this.baseUrl.replace(/^[a-z]+:\/\/[^/]+/i, '');
    const retries = o.retries ?? (o.idempotencyKey || method === 'GET' ? 3 : 0);
    let clockFixed = false;
    for (let attempt = 0; ; attempt++) {
      if (o.signed) {
        headers['Bilyon-Proof'] = o.signed.header;
      } else if (this.signer) { // fresh for every attempt: a signature's nonce works once
        headers['Bilyon-Proof'] = await this.signer.proof(method, prefix + path, text ?? '', token);
      }
      let res;
      try {
        res = await this.fetchImpl(this.baseUrl + path, {method, headers, body: text});
      } catch (e) {
        if (attempt < retries) {
          await this.sleep(250 * 2 ** attempt);
          continue;
        }
        throw new NetworkError((e as Error).message || 'Network request failed');
      }
      if (res.status >= 500 && attempt < retries) {
        await this.sleep(250 * 2 ** attempt);
        continue;
      }
      const data = (await res.json().catch(() => ({}))) as {error?: {code: string; message: string;
        detail?: Record<string, unknown>}};
      if (res.status >= 400) {
        const err = data.error ?? {code: `HTTP_${res.status}`, message: 'Request failed'};
        if (err.code === 'PROOF_CLOCK' && this.signer && !clockFixed && typeof err.detail?.server_time === 'number') {
          this.signer.correctClock(err.detail.server_time); // the phone's clock is wrong; use the server's
          clockFixed = true;
          attempt -= 1;
          continue;
        }
        throw new ApiError(res.status, err.code, err.message, err.detail ?? {});
      }
      return data as T;
    }
  }

  // ---------------------------------------------------------------- auth (FIDO2)
  /** `enrol` (on a phone) also binds the session to the phone's key: it is called with the challenge id. */
  async register(handle: string, displayName: string, passkeys: PasskeyProvider,
                 enrol?: (ticket: string) => Promise<EnrolFields>): Promise<PhoneSession> {
    const opts = await this.request<{challenge_id: string; public_key: CreationOptionsJSON}>(
      'POST', '/v1/auth/register/options', {handle, display_name: displayName});
    const credential: RegistrationResponseJSON = await passkeys.create(opts.public_key);
    const s = await this.request<PhoneSession>('POST', '/v1/auth/register/verify',
      {challenge_id: opts.challenge_id, credential, device: enrol ? await enrol(opts.challenge_id) : undefined});
    this.token = s.session_token;
    return s;
  }

  async login(handle: string | null, passkeys: PasskeyProvider, enrol?: (ticket: string) => Promise<EnrolFields>):
    Promise<PhoneSession> {
    const opts = await this.request<{challenge_id: string; public_key: RequestOptionsJSON}>(
      'POST', '/v1/auth/login/options', {handle});
    const credential: AuthenticationResponseJSON = await passkeys.get(opts.public_key);
    const s = await this.request<PhoneSession>('POST', '/v1/auth/login/verify',
      {challenge_id: opts.challenge_id, credential, device: enrol ? await enrol(opts.challenge_id) : undefined});
    this.token = s.session_token;
    return s;
  }

  async stepUp(intent: Record<string, unknown>, passkeys: PasskeyProvider): Promise<string> {
    const opts = await this.request<{challenge_id: string; public_key: RequestOptionsJSON}>(
      'POST', '/v1/auth/step-up/options', {intent});
    const credential = await passkeys.get(opts.public_key);
    const r = await this.request<{step_up_token: string}>('POST', '/v1/auth/step-up/verify',
      {challenge_id: opts.challenge_id, credential});
    return r.step_up_token;
  }

  /** Confirm something the server described before it's needed. */
  async confirmed(confirm: StepUpAuthorizer, ask: ToConfirm | null): Promise<string | undefined> {
    return ask ? confirm(ask.intent, ask.methods, {need: ask.need, hash: ask.intent_hash}) : undefined;
  }

  /** Run `fn`; if the server asks for confirmation, confirm the returned intent (PIN sheet / biometrics) and
   *  retry once with the grant. Accepts a passkey provider (biometrics only) or an app-level authorizer. */
  async withStepUp<T>(confirm: PasskeyProvider | StepUpAuthorizer, fn: (stepUpToken?: string) => Promise<T>):
    Promise<T> {
    try {
      return await fn();
    } catch (e) {
      if (e instanceof ApiError && e.code === 'STEP_UP_REQUIRED' && e.detail.intent) {
        const intent = e.detail.intent as Record<string, unknown>;
        const token = typeof confirm === 'function'
          ? await confirm(intent, (e.detail.methods as string[] | undefined) ?? ['passkey'],
            {need: e.detail.need === 'all' ? 'all' : 'any', hash: String(e.detail.intent_hash ?? '')})
          : await this.stepUp(intent, confirm);
        return fn(token);
      }
      throw e;
    }
  }

  // ---------------------------------------------------------------- auth (phone + PIN)
  phoneStart(phone: string, purpose: 'sign_in' | 'reset_pin' = 'sign_in'): Promise<OtpStart> {
    return this.request('POST', '/v1/auth/phone/start', {phone, purpose});
  }

  phoneVerify(otpId: string, code: string): Promise<OtpVerified> {
    return this.request('POST', '/v1/auth/phone/verify', {otp_id: otpId, code});
  }

  private async adopt(s: PhoneSession): Promise<PhoneSession> {
    this.token = s.session_token;
    return s;
  }

  async phoneRegister(body: {ticket: string; handle: string; display_name: string; pin: string} & EnrolFields):
    Promise<PhoneSession> {
    return this.adopt(await this.request('POST', '/v1/auth/phone/register', body));
  }

  async phoneEnroll(body: {ticket: string; pin: string} & EnrolFields): Promise<PhoneSession> {
    return this.adopt(await this.request('POST', '/v1/auth/phone/enroll', body));
  }

  async pinLogin(body: {phone: string; device_id: string; pin: string; signals?: Record<string, unknown>}): Promise<PhoneSession> {
    this.token = null;
    return this.adopt(await this.request('POST', '/v1/auth/pin/login', body));
  }

  async bioLogin(auth: DeviceAuth, phone: string, deviceId: string): Promise<PhoneSession> {
    this.token = null;
    const path = '/v1/auth/bio/login';
    return this.adopt(await this.request('POST', path, undefined, {signed: await auth.bioLogin(phone, deviceId, path)}));
  }

  async pinReset(body: {ticket: string; new_pin: string} & EnrolFields): Promise<PhoneSession> {
    return this.adopt(await this.request('POST', '/v1/auth/pin/reset', body));
  }

  /** `prior`: the fingerprint / face grant for the same intent, when a large amount needs both. */
  async pinStepUp(intent: Record<string, unknown>, pin: string, prior?: string): Promise<string> {
    return (await this.request<{step_up_token: string}>('POST', '/v1/auth/step-up/pin', {intent, pin, prior})
    ).step_up_token;
  }

  async bioStepUp(auth: DeviceAuth, intent: Record<string, unknown>, intentHash: string, reason: string,
                  prior?: string): Promise<string> {
    const signed = await auth.bioConfirm(intentHash, reason);
    return (await this.request<{step_up_token: string}>('POST', '/v1/auth/step-up/bio', {intent, ...signed, prior})
    ).step_up_token;
  }

  enableBiometrics(key: {public_key: string; proof: string}, stepUpToken?: string): Promise<TrustedDeviceItem> {
    return this.request('POST', '/v1/me/biometrics', key, {stepUpToken});
  }

  disableBiometrics(): Promise<TrustedDeviceItem> {
    return this.request('DELETE', '/v1/me/biometrics');
  }

  /** Before sign-in, signed by this phone: has anything been changed from another phone? */
  deviceStatus(phone: string, deviceId: string): Promise<DeviceStatus> {
    return this.request('POST', '/v1/auth/device/status', {phone, device_id: deviceId}, {asPhone: true});
  }

  freezeFromDevice(phone: string, deviceId: string): Promise<{frozen: boolean}> {
    return this.request('POST', '/v1/auth/device/freeze', {phone, device_id: deviceId}, {asPhone: true});
  }

  freeze(): Promise<{frozen: boolean}> {
    return this.request('POST', '/v1/me/freeze', {});
  }

  unfreeze(stepUpToken?: string): Promise<{frozen: boolean}> {
    return this.request('POST', '/v1/me/unfreeze', {}, {stepUpToken});
  }

  webLogin(id: string): Promise<WebLoginInfo> {
    return this.request('GET', `/v1/auth/web-login/${id}`);
  }

  answerWebLogin(id: string, approve: boolean, number: number | null, stepUpToken?: string):
    Promise<{approved: boolean}> {
    return this.request('POST', `/v1/auth/web-login/${id}`, {approve, number}, {stepUpToken});
  }

  /** Sockets open with a ticket that works once, so the session token never ends up in a URL. */
  async socketTicket(): Promise<string> {
    return (await this.request<{ticket: string}>('POST', '/v1/realtime/ticket', {})).ticket;
  }

  changePin(oldPin: string, newPin: string): Promise<{status: string}> {
    return this.request('POST', '/v1/me/pin', {old_pin: oldPin, new_pin: newPin});
  }

  linkPhoneStart(phone: string): Promise<OtpStart> {
    return this.request('POST', '/v1/me/phone/start', {phone});
  }

  linkPhone(body: {ticket: string; pin: string} & EnrolFields): Promise<{phone: string; device: DeviceCredential}> {
    return this.request('POST', '/v1/me/phone', body);
  }

  logout(everywhere = false): Promise<{revoked: number}> {
    return this.request('POST', `/v1/auth/logout${everywhere ? '?everywhere=true' : ''}`);
  }

  sessions(): Promise<{items: AuthSessionItem[]}> {
    return this.request('GET', '/v1/me/sessions');
  }

  revokeSession(id: string): Promise<unknown> {
    return this.request('DELETE', `/v1/me/sessions/${id}`);
  }

  trustedDevices(): Promise<{items: TrustedDeviceItem[]}> {
    return this.request('GET', '/v1/me/trusted-devices');
  }

  untrustDevice(id: string): Promise<unknown> {
    return this.request('DELETE', `/v1/me/trusted-devices/${id}`);
  }

  setAlwaysConfirm(on: boolean, pin?: string): Promise<Me> {
    return this.request('PATCH', '/v1/me', {always_confirm: on, pin});
  }

  // ---------------------------------------------------------------- wallet
  me(): Promise<Me> {
    return this.request('GET', '/v1/me');
  }

  openWallet(currency: string): Promise<Account> {
    return this.request('POST', '/v1/wallets', {currency});
  }

  deposit(currency: string, amount: number, key = uuidv4()): Promise<{balance: number}> {
    return this.request('POST', '/v1/sandbox/deposits', {currency, amount}, {idempotencyKey: key});
  }

  transfer(body: {to_handle: string; amount: number; currency: string; quote_id?: string; memo?: string},
           key: string, stepUpToken?: string): Promise<{entry_id: string; to: string}> {
    return this.request('POST', '/v1/transfers', body, {idempotencyKey: key, stepUpToken});
  }

  transactions(): Promise<{items: {entry_id: string; kind: string; amount: number; currency: string;
    account_kind: string; created_at: string}[]}> {
    return this.request('GET', '/v1/transactions');
  }

  // ---------------------------------------------------------------- FX
  quote(body: {sell_currency: string; buy_currency: string; sell_amount?: number; buy_amount?: number}): Promise<Quote> {
    return this.request('POST', '/v1/fx/quotes', body);
  }

  executeQuote(id: string, key: string, stepUpToken?: string): Promise<{entry_id: string}> {
    return this.request('POST', `/v1/fx/quotes/${id}/execute`, undefined, {idempotencyKey: key, stepUpToken});
  }

  // ---------------------------------------------------------------- directory / social / links
  resolve(handle: string, platform?: string): Promise<DirectoryEntry> {
    const q = platform ? `?platform=${encodeURIComponent(platform)}` : '';
    return this.request('GET', `/v1/directory/${encodeURIComponent(handle.replace(/^@/, ''))}${q}`);
  }

  createLink(amount: number, currency: string, ttlSeconds: number, memo: string, key = uuidv4(),
             stepUpToken?: string): Promise<{id: string; url: string; app_url: string; expires_at: string}> {
    return this.request('POST', '/v1/links', {amount, currency, ttl_seconds: ttlSeconds, memo},
      {idempotencyKey: key, stepUpToken});
  }

  /** Send to a number that has no wallet yet: they get an SMS, and the money lands when they join. */
  sendToPhone(phone: string, amount: number, currency: string, memo: string, key: string, stepUpToken?: string):
    Promise<{id: string; expires_at: string}> {
    return this.request('POST', '/v1/links', {amount, currency, ttl_seconds: 7 * 24 * 3600, memo, to_phone: phone},
      {idempotencyKey: key, stepUpToken});
  }

  lookupPhone(phone: string): Promise<{found: boolean; phone: string; person: DirectoryEntry | null}> {
    return this.request('POST', '/v1/directory/phone', {phone});
  }

  claimLink(id: string, secret: string): Promise<{status: string; amount: number; currency: string}> {
    return this.request('POST', `/v1/links/${id}/claim`, {secret});
  }

  // ---------------------------------------------------------------- offline
  devices(): Promise<{items: Device[]}> {
    return this.request('GET', '/v1/devices');
  }

  offlineBootstrap(): Promise<OfflineBootstrap> {
    return this.request('GET', '/v1/offline/bootstrap');
  }

  /** Set money aside for offline payments (and, the first time, register the key that will sign them). */
  loadOffline(body: {name: string; public_key: string; proof: string; amount: number; currency: string},
              confirm: StepUpAuthorizer, key = uuidv4()):
    Promise<{id: string; allowance_cose: string; cap_amount: number; expires_at: string}> {
    return this.withStepUp(confirm, stepUpToken =>
      this.request('POST', '/v1/offline/load', body, {idempotencyKey: key, stepUpToken}));
  }

  async syncOffline(bundles: OfflineBundle[]): Promise<SyncResult[]> {
    return (await this.request<{results: SyncResult[]}>('POST', '/v1/offline/sync', {bundles}, {retries: 2})).results;
  }

  // ---------------------------------------------------------------- gestures / split
  createGesture(kind: 'FLICK' | 'GRAB', amount: number, currency: string, receiverHandle: string):
    Promise<{id: string; state: string; ws_path: string; /** What to confirm before the throw, if anything. */ confirm: ToConfirm | null}> {
    return this.request('POST', '/v1/gestures', {kind, amount, currency, receiver_handle: receiverHandle});
  }

  /** Money being thrown to me at this moment. */
  incomingGestures(): Promise<{items: IncomingThrow[]}> {
    return this.request('GET', '/v1/gestures/incoming');
  }

  declineGesture(id: string): Promise<{declined: boolean}> {
    return this.request('POST', `/v1/gestures/${id}/decline`, {});
  }

  /** The server's clock, and whether it is an online test system, where no money is real. */
  serverInfo(): Promise<{server_ms: number; test_system?: boolean}> {
    return this.request('GET', '/v1/time');
  }

  async clockOffset(now: () => number = () => Date.now()): Promise<number> {
    const t0 = now();
    const {server_ms} = await this.serverInfo();
    const t1 = now();
    return Math.round(server_ms - (t0 + t1) / 2);
  }

  shake(body: {client_ts_ms: number; clock_offset_ms: number; lat?: number; lon?: number; geohash?: string;
    total_amount?: number; currency?: string}): Promise<{group_id: string; closes_at_ms: number}> {
    return this.request('POST', '/v1/split/shakes', body);
  }

  /** Who shook at the same table at the same moment. */
  splitGroup(id: string): Promise<SplitGroup> {
    return this.request('GET', `/v1/split/groups/${id}`);
  }

  /** People without an `amount` share whatever is left equally. */
  splitBill(body: {total_amount: number; currency: string; memo: string; include_me: boolean;
    people: {handle: string; amount?: number}[]}, key: string): Promise<SplitBill> {
    return this.request('POST', '/v1/split/bills', body, {idempotencyKey: key});
  }

  async splitBills(): Promise<SplitBill[]> {
    return (await this.request<{items: SplitBill[]}>('GET', '/v1/split/bills')).items;
  }

  getSplitBill(id: string): Promise<SplitBill> {
    return this.request('GET', `/v1/split/bills/${id}`);
  }

  remindSplitBill(id: string): Promise<SplitBill> {
    return this.request('POST', `/v1/split/bills/${id}/remind`);
  }

  // ---------------------------------------------------------------- history, contacts, account
  history(params: {limit?: number; cursor?: string | null; currency?: string; direction?: 'in' | 'out';
    kind?: string; wallet_only?: boolean} = {}): Promise<{items: HistoryItem[]; next_cursor: string | null}> {
    const q = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '')
      .map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join('&');
    return this.request('GET', `/v1/transactions${q ? `?${q}` : ''}`);
  }

  transaction(entryId: string): Promise<TransactionDetail> {
    return this.request('GET', `/v1/transactions/${entryId}`);
  }

  recentContacts(): Promise<{items: (Counterparty & {last_interaction: string})[]}> {
    return this.request('GET', '/v1/contacts/recent');
  }

  limits(currency = 'ETB'): Promise<Limits> {
    return this.request('GET', `/v1/me/limits?currency=${currency}`);
  }

  updateProfile(displayName: string): Promise<Me> {
    return this.request('PATCH', '/v1/me', {display_name: displayName});
  }

  securityEvents(): Promise<{items: SecurityEventItem[]}> {
    return this.request('GET', '/v1/me/security-events');
  }

  passkeysList(): Promise<{items: Passkey[]}> {
    return this.request('GET', '/v1/me/passkeys');
  }

  removePasskey(id: string): Promise<unknown> {
    return this.request('DELETE', `/v1/me/passkeys/${id}`);
  }

  revokeDevice(id: string): Promise<Device> {
    return this.request('DELETE', `/v1/devices/${id}`);
  }

  // ---------------------------------------------------------------- payment requests
  requests(direction?: 'incoming' | 'outgoing', status?: string): Promise<{items: PaymentRequestItem[]}> {
    const q = [direction && `direction=${direction}`, status && `status=${status}`].filter(Boolean).join('&');
    return this.request('GET', `/v1/requests${q ? `?${q}` : ''}`);
  }

  createRequest(body: {from_handle: string; amount: number; currency: string; memo?: string}):
    Promise<PaymentRequestItem> {
    return this.request('POST', '/v1/requests', body);
  }

  payRequest(id: string, key: string, stepUpToken?: string): Promise<PaymentRequestItem> {
    return this.request('POST', `/v1/requests/${id}/pay`, undefined, {idempotencyKey: key, stepUpToken});
  }

  declineRequest(id: string): Promise<PaymentRequestItem> {
    return this.request('POST', `/v1/requests/${id}/decline`);
  }

  cancelRequest(id: string): Promise<PaymentRequestItem> {
    return this.request('POST', `/v1/requests/${id}/cancel`);
  }

  // ---------------------------------------------------------------- mini-apps
  /** The demo coffee shop's own server, played by ours. Not there in production. */
  demoOrder(item: string): Promise<{intent_id: string; item: string; amount: number; currency: string}> {
    return this.request('POST', '/try/order', {item});
  }

  miniAppIntent(id: string): Promise<{id: string; app_name: string; amount: number; currency: string; memo: string;
    status: string}> {
    return this.request('GET', `/v1/miniapps/intents/${id}`);
  }

  approveMiniAppIntent(id: string, stepUpToken?: string): Promise<{id: string; status: string}> {
    return this.request('POST', `/v1/miniapps/intents/${id}/approve`, undefined, {stepUpToken, retries: 2});
  }

  // ---------------------------------------------------------------- merchants: paying as a customer
  lookupMerchant(shortCode: string): Promise<MerchantPublic> {
    return this.request('GET', `/v1/merchants/lookup/${encodeURIComponent(shortCode)}`);
  }

  buyGoods(body: {short_code: string; amount: number; currency: string; reference?: string}, key: string,
           stepUpToken?: string): Promise<MerchantPayment> {
    return this.request('POST', '/v1/pay/merchant', body, {idempotencyKey: key, stepUpToken});
  }

  checkout(id: string): Promise<MerchantPayment> {
    return this.request('GET', `/v1/pay/checkout/${id}`);
  }

  confirmCheckout(id: string, key: string, stepUpToken?: string): Promise<MerchantPayment> {
    return this.request('POST', `/v1/pay/checkout/${id}/confirm`, undefined, {idempotencyKey: key, stepUpToken});
  }

  declineCheckout(id: string): Promise<MerchantPayment> {
    return this.request('POST', `/v1/pay/checkout/${id}/decline`);
  }

  paymentPrompts(): Promise<{items: MerchantPayment[]}> {
    return this.request('GET', '/v1/pay/prompts');
  }

  // ---------------------------------------------------------------- merchants: running a business
  createMerchant(name: string, category: string): Promise<MerchantDashboard> {
    return this.request('POST', '/v1/merchants', {name, category});
  }

  merchantDashboard(business?: string): Promise<MerchantDashboard> {
    return this.request('GET', '/v1/merchants/me', undefined, {business});
  }

  /** Shops I own or work at. */
  businessCheck(id: string): Promise<BusinessCheck> {
    return this.request('GET', `/v1/businesses/${id}/check`);
  }

  submitBusinessCheck(id: string, body: {legal_name: string; tax_id: string; licence_number: string; document_base64: string}):
    Promise<BusinessCheck> {
    return this.request('POST', `/v1/businesses/${id}/check`, body);
  }

  businesses(): Promise<{items: BusinessItem[]}> {
    return this.request('GET', '/v1/businesses');
  }

  merchantPayments(params: {status?: string; q?: string; before?: string; limit?: number} = {}, business?: string):
    Promise<{items: MerchantPayment[]; next_before: string | null}> {
    const q = Object.entries(params).filter(([, v]) => v !== undefined && v !== '')
      .map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join('&');
    return this.request('GET', `/v1/payments${q ? `?${q}` : ''}`, undefined, {business});
  }

  createCheckout(body: {amount: number; currency: string; title?: string; tx_ref?: string; phone_number?: string;
    capture?: 'automatic' | 'manual'},
                 business?: string): Promise<MerchantPayment> {
    return this.request('POST', '/v1/checkout/initialize', body, {business});
  }

  pushCheckout(txRef: string, phone: string, business?: string): Promise<MerchantPayment> {
    return this.request('POST', `/v1/checkout/${encodeURIComponent(txRef)}/push`, {phone_number: phone}, {business});
  }

  cancelCheckout(txRef: string, business?: string): Promise<MerchantPayment> {
    return this.request('POST', `/v1/checkout/${encodeURIComponent(txRef)}/cancel`, undefined, {business});
  }

  // ---------------------------------------------------------------- paying on somebody else's phone
  guestPay(): Promise<GuestPaySettings> {
    return this.request('GET', '/v1/me/guest-pay');
  }

  guestPayOn(body: {pin: string; per_payment: number; per_day: number}, stepUpToken?: string): Promise<GuestPaySettings> {
    return this.request('POST', '/v1/me/guest-pay', body, {stepUpToken});
  }

  guestPayOff(): Promise<GuestPaySettings> {
    return this.request('DELETE', '/v1/me/guest-pay');
  }

  guestPayLinkFace(stepUpToken?: string): Promise<IdentityStart> {
    return this.request('POST', '/v1/me/guest-pay/face', {}, {stepUpToken});
  }

  guestPayNotMe(id: string): Promise<{number: string}> {
    return this.request('POST', `/v1/me/guest-pay/${id}/not-me`, {});
  }

  guestStart(body: {phone: string; amount: number; currency: string; title?: string; till?: string; business?: string}):
    Promise<GuestStart> {
    return this.request('POST', '/v1/guest', body);
  }

  guest(id: string): Promise<GuestPayment> {
    return this.request('GET', `/v1/guest/${id}`);
  }

  guestCode(id: string): Promise<{sent: boolean; resend: boolean; dev_code?: string; test_code?: boolean}> {
    return this.request('POST', `/v1/guest/${id}/code`, {});
  }

  guestFace(id: string): Promise<IdentityStart> {
    return this.request('POST', `/v1/guest/${id}/face`, {});
  }

  guestConfirm(id: string, sealed: string): Promise<GuestPayment> {
    return this.request('POST', `/v1/guest/${id}/confirm`, {sealed}, {retries: 2});
  }

  /** Sandbox only: finishes a pretend face check. */
  simulatedFace(checkId: string, subject: string): Promise<{done: boolean}> {
    return this.request('POST', `/v1/identity/simulated/${checkId}`, {subject});
  }

  verifyCheckout(txRef: string, business?: string): Promise<MerchantPayment> {
    return this.request('GET', `/v1/checkout/verify/${encodeURIComponent(txRef)}`, undefined, {business});
  }

  refund(txRef: string, amount: number | null, reason: string, key = uuidv4(), business?: string):
    Promise<{id: string; amount: number; currency: string; status: 'succeeded' | 'pending' | 'failed'}> {
    return this.request('POST', '/v1/refunds', {tx_ref: txRef, amount, reason}, {idempotencyKey: key, business});
  }

  /** Charge money the customer set aside: all of it, or less (the rest goes back at once). */
  charge(txRef: string, amount: number | null, business?: string): Promise<MerchantPayment> {
    return this.request('POST', `/v1/checkout/${encodeURIComponent(txRef)}/capture`, {amount}, {business});
  }

  bulkPayouts(): Promise<{items: BulkPayout[]}> {
    return this.request('GET', '/v1/bulk-payouts');
  }

  /** Only prepares the list. Nothing is sent before `approveBulkPayout`, on the owner's phone. */
  prepareBulkPayout(title: string, items: {name: string; phone_number?: string; bank?: string; account_number?: string;
    amount: number; note?: string}[], key = uuidv4()): Promise<BulkPayout> {
    return this.request('POST', '/v1/bulk-payouts', {title, items}, {idempotencyKey: key});
  }

  bulkPayout(id: string): Promise<BulkPayout & {items: BulkPayoutItem[]}> {
    return this.request('GET', `/v1/bulk-payouts/${id}`);
  }

  approveBulkPayout(id: string, body: {amount: number; count: number; accept_different_names: boolean}, stepUpToken?: string):
    Promise<BulkPayout & {items: BulkPayoutItem[]}> {
    return this.request('POST', `/v1/bulk-payouts/${id}/approve`, body, {stepUpToken});
  }

  cancelBulkPayout(id: string): Promise<BulkPayout> {
    return this.request('POST', `/v1/bulk-payouts/${id}/cancel`);
  }

  merchantPayout(amount: number, currency: string, key = uuidv4()): Promise<{balance: number; amount: number}> {
    return this.request('POST', '/v1/merchants/me/payouts', {amount, currency}, {idempotencyKey: key});
  }

  apiKeys(): Promise<{items: ApiKeyItem[]}> {
    return this.request('GET', '/v1/merchants/me/keys');
  }

  createApiKeys(revokeExisting = false): Promise<{secret: ApiKeyItem}> {
    return this.request('POST', '/v1/merchants/me/keys', {revoke_existing: revokeExisting});
  }

  revokeApiKey(id: string): Promise<unknown> {
    return this.request('DELETE', `/v1/merchants/me/keys/${id}`);
  }

  webhooks(): Promise<{items: WebhookItem[]; event_types: string[]}> {
    return this.request('GET', '/v1/merchants/me/webhooks');
  }

  addWebhook(url: string, events: string[] = []): Promise<WebhookItem> {
    return this.request('POST', '/v1/merchants/me/webhooks', {url, events});
  }

  deleteWebhook(id: string): Promise<unknown> {
    return this.request('DELETE', `/v1/merchants/me/webhooks/${id}`);
  }

  testWebhook(id: string): Promise<DeliveryItem> {
    return this.request('POST', `/v1/merchants/me/webhooks/${id}/test`);
  }

  deliveries(): Promise<{items: DeliveryItem[]}> {
    return this.request('GET', '/v1/merchants/me/deliveries');
  }

  retryDelivery(id: number): Promise<DeliveryItem> {
    return this.request('POST', `/v1/merchants/me/deliveries/${id}/retry`);
  }

  // ---------------------------------------------------------------- money in from outside, and out to banks
  topUps(): Promise<{ways: TopUpWay[]; minimum: number; maximum: number; left_today: number; recent: TopUp[]}> {
    return this.request('GET', '/v1/me/top-ups');
  }

  startTopUp(method: TopUpWay['code'], amount: number, phone: string, key: string): Promise<TopUp> {
    return this.request('POST', '/v1/me/top-ups', {method, amount, phone_number: phone}, {idempotencyKey: key});
  }

  topUp(id: string): Promise<TopUp> {
    return this.request('GET', `/v1/me/top-ups/${id}`);
  }

  bankTransfers(): Promise<{banks: Bank[]; fee: number; minimum: number; recent: BankPayee[]; items: BankTransferItem[]}> {
    return this.request('GET', '/v1/bank-transfers');
  }

  lookUpAccount(bank: string, account: string): Promise<BankPayee & {fee: number}> {
    return this.request('POST', '/v1/bank-transfers/lookup', {bank, account_number: account});
  }

  /** `account_name` is the name the person saw and agreed to; the server refuses if the bank says otherwise now. */
  sendToBank(body: {bank: string; account_number: string; account_name: string; amount: number; note: string}, key: string,
             stepUpToken?: string): Promise<BankTransferItem> {
    return this.request('POST', '/v1/bank-transfers', body, {idempotencyKey: key, stepUpToken});
  }

  bankTransfer(id: string): Promise<BankTransferItem> {
    return this.request('GET', `/v1/bank-transfers/${id}`);
  }

  // ---------------------------------------------------------------- bills & airtime
  billers(): Promise<{items: Biller[]}> {
    return this.request('GET', '/v1/billers');
  }

  billLookup(biller: string, account: string): Promise<BillLookup> {
    return this.request('POST', '/v1/bills/lookup', {biller, account_number: account});
  }

  payBill(body: {biller: string; account_number: string; amount: number; save_as?: string}, key: string,
          stepUpToken?: string): Promise<BillPaymentItem> {
    return this.request('POST', '/v1/bills', body, {idempotencyKey: key, stepUpToken});
  }

  myMerchantPayments(): Promise<{items: MerchantPaymentItem[]; reasons: {code: string; label: string}[]}> {
    return this.request('GET', '/v1/me/payments');
  }

  myDisputes(): Promise<{items: DisputeItem[]}> {
    return this.request('GET', '/v1/me/disputes');
  }

  dispute(id: string): Promise<DisputeItem> {
    return this.request('GET', `/v1/me/disputes/${id}`);
  }

  openDispute(body: {payment_id: string; reason: string; note: string; amount?: number}): Promise<DisputeItem> {
    return this.request('POST', '/v1/me/disputes', body);
  }

  withdrawDispute(id: string): Promise<DisputeItem> {
    return this.request('POST', `/v1/me/disputes/${id}/withdraw`);
  }

  cashouts(): Promise<{items: WithdrawalItem[]; fee_rules: {bps: number; min: number; max: number}}> {
    return this.request('GET', '/v1/cashout');
  }

  createCashout(amount: number, key: string, stepUpToken?: string): Promise<WithdrawalItem> {
    return this.request('POST', '/v1/cashout', {amount}, {idempotencyKey: key, stepUpToken});
  }

  cancelCashout(id: string): Promise<WithdrawalItem> {
    return this.request('POST', `/v1/cashout/${id}/cancel`);
  }

  agentMe(): Promise<AgentMe> {
    return this.request('GET', '/v1/agent/me');
  }

  agentCashIn(phone: string, amount: number, key: string, stepUpToken?: string): Promise<AgentTx> {
    return this.request('POST', '/v1/agent/cashin', {phone, amount}, {idempotencyKey: key, stepUpToken});
  }

  agentRedeem(phone: string, code: string): Promise<WithdrawalItem & {customer: string; give_cash: number}> {
    return this.request('POST', '/v1/agent/cashout', {phone, code});
  }

  agentTopUp(amount: number, key: string): Promise<AgentTx & {float: number}> {
    return this.request('POST', '/v1/agent/float', {amount}, {idempotencyKey: key});
  }

  linkPreview(id: string): Promise<LinkPreview> {
    return this.request('GET', `/v1/links/${id}`);
  }

  bills(): Promise<{items: BillPaymentItem[]}> {
    return this.request('GET', '/v1/bills');
  }

  savedBillers(): Promise<{items: SavedBillerItem[]}> {
    return this.request('GET', '/v1/bills/saved');
  }

  removeSavedBiller(id: string): Promise<unknown> {
    return this.request('DELETE', `/v1/bills/saved/${id}`);
  }

  // ---------------------------------------------------------------- inbox, KYC, statements, settings
  notifications(before?: string): Promise<{items: NotificationItem[]; unread: number; next_before: string | null}> {
    return this.request('GET', `/v1/notifications${before ? `?before=${before}` : ''}`);
  }

  markNotificationsRead(ids: string[] = []): Promise<{marked: number}> {
    return this.request('POST', '/v1/notifications/read', {ids});
  }

  kyc(): Promise<KycStatus> {
    return this.request('GET', '/v1/me/kyc');
  }

  submitKyc(body: {level: number; full_name: string; date_of_birth: string; id_type: string; id_number: string;
    address?: string; document_base64?: string}): Promise<KycStatus> {
    return this.request('POST', '/v1/me/kyc', body);
  }

  statementLink(month: string, currency: string, format: 'pdf' | 'csv' = 'pdf'): Promise<{url: string}> {
    return this.request('POST', '/v1/statements', {month, currency, format});
  }

  setSmsReceipts(on: boolean): Promise<Me> {
    return this.request('PATCH', '/v1/me', {sms_receipts: on});
  }

  // ---------------------------------------------------------------- links, invoices, subscriptions
  paymentLink(slug: string): Promise<PaymentLinkItem> {
    return this.request('GET', `/v1/pay/links/${encodeURIComponent(slug)}`);
  }

  checkoutForLink(slug: string, amount?: number): Promise<MerchantPayment> {
    return this.request('POST', `/v1/pay/links/${encodeURIComponent(slug)}`, {amount: amount ?? null});
  }

  invoice(id: string): Promise<InvoiceItem> {
    return this.request('GET', `/v1/pay/invoices/${id}`);
  }

  checkoutForInvoice(id: string): Promise<MerchantPayment> {
    return this.request('POST', `/v1/pay/invoices/${id}`);
  }

  myInvoices(): Promise<{items: InvoiceItem[]}> {
    return this.request('GET', '/v1/me/invoices');
  }

  plan(id: string): Promise<PlanItem> {
    return this.request('GET', `/v1/pay/plans/${id}`);
  }

  subscribe(planId: string, stepUpToken?: string): Promise<SubscriptionItem> {
    return this.request('POST', '/v1/me/subscriptions', {plan_id: planId}, {stepUpToken});
  }

  mySubscriptions(): Promise<{items: SubscriptionItem[]}> {
    return this.request('GET', '/v1/me/subscriptions');
  }

  cancelSubscription(id: string, immediately = false): Promise<SubscriptionItem> {
    return this.request('POST', `/v1/me/subscriptions/${id}/cancel`, {immediately});
  }
}
