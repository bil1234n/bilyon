import type {NavigatorScreenParams} from '@react-navigation/native';
import type {NativeStackScreenProps} from '@react-navigation/native-stack';
import type {IncomingThrow, MerchantPayment, OtpStart} from '../api/client';

export type AuthStackParams = {
  Phone: undefined;
  Otp: {otp: OtpStart; purpose: 'sign_in' | 'reset_pin'};
  ProfileSetup: {ticket: string; phone: string};
  CreatePin: {mode: 'register' | 'reset'; ticket: string; phone: string; handle?: string; displayName?: string};
  PinLogin: {mode: 'login'} | {mode: 'enroll'; ticket: string; phone: string; name: string} | undefined;
  Auth: {mode: 'signup' | 'signin'};
};

export type TabParams = {
  Home: undefined;
  Activity: undefined;
  Pay: undefined;
  Offline: undefined;
  Profile: undefined;
};

export type MainStackParams = {
  Tabs: NavigatorScreenParams<TabParams> | undefined;
  Send: {handle?: string; amount?: number} | undefined;
  Request: {handle?: string} | undefined;
  Receive: undefined;
  Requests: undefined;
  TransactionDetail: {entryId: string};
  Convert: undefined;
  Split: {billId?: string} | undefined;
  MiniApps: undefined;
  Security: undefined;
  Devices: undefined;
  Limits: undefined;
  Simulator: undefined;
  /** Touch-to-pay opened from somewhere else: a scanned code to pay, or a till asking for an amount. */
  Touch: {offer?: string; collect?: {cardId?: string; amount?: number; orderId?: string; reference?: string}} | undefined;
  /** Throw money to somebody across the table, and the other side of that. */
  Flick: undefined;
  Catch: {offer: IncomingThrow};
  /** The till: one sale for the shop I own or work at. */
  Sale: {business: string; name: string; verified: boolean};
  /** Let somebody pay a shop with my phone. */
  PayHere: undefined;
  GuestPay: undefined;
  WebLogin: {id: string};
  PayMerchant: {shortCode?: string} | undefined;
  Checkout: {id: string};
  Receipt: {payment: MerchantPayment};
  Business: {id?: string} | undefined;
  BusinessDeveloper: undefined;
  BusinessCheck: {id: string; name: string};
  BulkPayout: {id?: string};
  BusinessPayment: {payment: MerchantPayment};
  ChangePin: undefined;
  Bills: {category?: string} | undefined;
  BillPay: {biller: string; account?: string};
  BillReceipt: {bill: import('../api/client').BillPaymentItem};
  Notifications: undefined;
  Verification: undefined;
  Subscriptions: undefined;
  Subscribe: {planId: string};
  PayLink: {slug: string};
  Invoice: {id: string};
  Scan: undefined;
  CashOut: undefined;
  AddMoney: undefined;
  ToBank: undefined;
  Agent: undefined;
  Claim: {id: string; secret: string};
  BusinessPayments: undefined;
  NewDispute: {payment: import('../api/client').MerchantPaymentItem; reasons: {code: string; label: string}[]};
  DisputeDetail: {id: string};
  Statements: undefined;
};

export type MainScreenProps<K extends keyof MainStackParams> = NativeStackScreenProps<MainStackParams, K>;
export type AuthScreenProps<K extends keyof AuthStackParams> = NativeStackScreenProps<AuthStackParams, K>;
