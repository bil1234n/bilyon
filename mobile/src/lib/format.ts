import type {HistoryItem} from '../api/client';
import type {IconName} from '../ui/Icon';

const KIND: Record<string, {label: string; icon: IconName}> = {
  P2P: {label: 'Payment', icon: 'send'},
  DEPOSIT: {label: 'Added money', icon: 'plus'},
  FX_EXCHANGE: {label: 'Currency exchange', icon: 'swap'},
  FX_TRANSFER: {label: 'Payment abroad', icon: 'globe'},
  GESTURE_FLICK: {label: 'Flicked over', icon: 'flick'},
  GESTURE_GRAB: {label: 'Tap and drop', icon: 'flick'},
  LINK_ESCROW: {label: 'Sent by link', icon: 'link'},
  LINK_CLAIM: {label: 'Received by link', icon: 'link'},
  LINK_REFUND: {label: 'Link money returned', icon: 'refresh'},
  OFFLINE_RESERVE: {label: 'Moved to offline money', icon: 'offline'},
  OFFLINE_SETTLE: {label: 'Touch payment', icon: 'touch'},
  OFFLINE_RELEASE: {label: 'Offline money returned', icon: 'refresh'},
  MINIAPP_PAYMENT: {label: 'Mini-app purchase', icon: 'grid'},
  SPLIT_PAYMENT: {label: 'Split bill', icon: 'split'},
  REQUEST_PAYMENT: {label: 'Request paid', icon: 'request'},
  MERCHANT_PAYMENT: {label: 'Paid a shop', icon: 'store'},
  GUEST_PAYMENT: {label: 'Paid on their phone', icon: 'store'},
  MERCHANT_REFUND: {label: 'Refund', icon: 'undo'},
  MERCHANT_REFUND_REVERSED: {label: 'Refund came back', icon: 'refresh'},
  EXTERNAL_PAYMENT: {label: 'Paid another way', icon: 'store'},
  PAYMENT_HOLD: {label: 'Set aside for a shop', icon: 'lock'},
  PAYMENT_HOLD_RELEASED: {label: 'Set-aside money returned', icon: 'refresh'},
  BULK_PAYOUT: {label: 'Paid people', icon: 'send'},
  BULK_PAYOUT_PAID: {label: 'Paid by a business', icon: 'store'},
  BULK_PAYOUT_RETURNED: {label: 'Payment came back', icon: 'refresh'},
  MERCHANT_PAYOUT: {label: 'From your shop', icon: 'download'},
  BILL_PAYMENT: {label: 'Bill', icon: 'bolt'},
  BILL_REFUND: {label: 'Bill refunded', icon: 'undo'},
  CASHOUT_HOLD: {label: 'Set aside for cash', icon: 'cashout'},
  CASH_OUT: {label: 'Cash out', icon: 'cashout'},
  AGENT_FLOAT_TOPUP: {label: 'Agent float', icon: 'cashout'},
  FLOAT_TOPUP: {label: 'Agent float', icon: 'cashout'},
  CASHOUT_RELEASE: {label: 'Cash code cancelled', icon: 'refresh'},
  CASH_IN: {label: 'Cash in', icon: 'plus'},
  DISPUTE_HOLD: {label: 'Held for a dispute', icon: 'shield'},
  DISPUTE_RELEASE: {label: 'Dispute settled', icon: 'shield'},
  TOP_UP: {label: 'Added money', icon: 'plus'},
  BANK_TRANSFER: {label: 'To a bank', icon: 'bank'},
  BANK_TRANSFER_RETURNED: {label: 'Bank sent it back', icon: 'refresh'},
  BANK_PAYOUT: {label: 'To the bank', icon: 'download'},
  BANK_PAYOUT_RETURNED: {label: 'Bank payout returned', icon: 'refresh'},
  ADJUSTMENT: {label: 'Correction by Bilyon', icon: 'shield'},
};

/** Somebody who paid from outside has no name or face to show, so show how they paid. */
export function payerIcon(p: {customer: unknown; method: string; status: string}): IconName | undefined {
  if (p.customer) {
    return undefined;
  }
  return p.method === 'card' ? 'card' : p.method === 'telebirr' || p.method === 'mpesa' ? 'phone' : 'clock';
}

/** "M-PESA" must not be split at its hyphen when a line wraps. */
export const unbroken = (name: string): string => name.replace(/-/g, '\u2011');

export function kindMeta(kind: string): {label: string; icon: IconName} {
  return KIND[kind] ?? {label: kind.replace(/_/g, ' ').toLowerCase().replace(/^\w/, c => c.toUpperCase()),
    icon: 'activity'};
}

/** Human title for a history row: the counterparty when there is one, else what happened. */
export function txTitle(item: Pick<HistoryItem, 'kind' | 'counterparty' | 'direction'>): string {
  if (item.counterparty) {
    return item.counterparty.display_name || `@${item.counterparty.handle}`;
  }
  return kindMeta(item.kind).label;
}

/** What it was, what for, and when, leaving out whatever the title already says. */
export function txSubtitle(item: Pick<HistoryItem, 'kind' | 'counterparty' | 'meta'>, when: string): string {
  const memo = typeof item.meta?.memo === 'string' ? item.meta.memo : '';
  return [item.counterparty ? kindMeta(item.kind).label : '', memo, when].filter(Boolean).join(', ');
}

export function timeLabel(iso: string): string {
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export function dayLabel(iso: string, now: Date = new Date()): string {
  const d = new Date(iso);
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((start(now) - start(d)) / 86_400_000);
  if (diff === 0) {
    return 'Today';
  }
  if (diff === 1) {
    return 'Yesterday';
  }
  return dateLabel(iso, now);
}

/** "1 Jan", with the year only when it isn't this one: for dates ahead. */
export function dateLabel(iso: string, now: Date = new Date()): string {
  const d = new Date(iso);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${d.getFullYear() === now.getFullYear() ? '' : ` ${d.getFullYear()}`}`;
}

/** "25 Dec 2026, 17:10": for receipts, which are read long after today. */
export function stamp(iso: string): string {
  const d = new Date(iso);
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}, ${timeLabel(iso)}`;
}

export function relativeTime(iso: string, now: number = Date.now()): string {
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 60) {
    return 'just now';
  }
  if (s < 3600) {
    return `${Math.floor(s / 60)} min ago`;
  }
  if (s < 86_400) {
    return `${Math.floor(s / 3600)} h ago`;
  }
  return dayLabel(iso, new Date(now));
}

export function groupByDay<T extends {created_at: string}>(items: T[], now: Date = new Date()):
  {title: string; data: T[]}[] {
  const out: {title: string; data: T[]}[] = [];
  for (const it of items) {
    const title = dayLabel(it.created_at, now);
    const last = out[out.length - 1];
    if (last && last.title === title) {
      last.data.push(it);
    } else {
      out.push({title, data: [it]});
    }
  }
  return out;
}

export function greeting(date: Date = new Date()): string {
  const h = date.getHours();
  return h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
}

export function firstName(displayName: string): string {
  return displayName.trim().split(/\s+/)[0] ?? displayName;
}
