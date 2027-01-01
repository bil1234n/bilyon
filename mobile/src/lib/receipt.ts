/** What a receipt says, worked out from a transaction. */
import type {TransactionDetail} from '../api/client';
import {kindMeta, stamp} from './format';
import {formatMinor} from './money';

const str = (v: unknown): string => (typeof v === 'string' || typeof v === 'number' ? String(v) : '');

/** The lines under the amount. Only what's known, in the order people look for it. */
export function receiptLines(tx: TransactionDetail): [string, string][] {
  const m = tx.meta;
  const wallet = tx.legs.find(l => l.account_kind === 'USER_WALLET') ?? tx.legs[0];
  const currency = wallet?.currency ?? 'ETB';
  const cp = tx.counterparty;
  const side = (wallet?.amount ?? 0) > 0 ? 'From' : 'To';
  const person = !!cp && !cp.merchant && !cp.biller && !cp.agent && !cp.bank;
  const lines: [string, string][] = [
    [side, cp?.display_name ?? ''],
    ['Bilyon name', person && cp?.handle ? `@${cp.handle}` : ''],
    ['Till', cp?.merchant ? cp.handle : ''],
    ['Bank', str(m.bank_name) ? `${str(m.bank_name)}, ending ${str(m.account)}` : ''],
    ['Account', tx.kind.startsWith('BILL') ? str(m.account) : ''],
    ['Account name', tx.kind.startsWith('BILL') ? str(m.account_name) : ''],
    ['Paid by', tx.kind === 'TOP_UP' ? str(m.payer) : ''],
    ['For', str(m.title)],
    ['Note', str(m.memo) || str(m.note)],
    ['Exchange rate', m.mid_rate ? Number(m.mid_rate).toFixed(4) : ''],
    ['Fee', Number(m.fee) > 0 ? formatMinor(Number(m.fee), currency) : ''],
    ['Date', stamp(tx.created_at)],
    ['Type', kindMeta(tx.kind).label],
    ['Number', str(m.number) || str(m.ref_id) || str(m.reference) || tx.entry_id.slice(0, 8).toUpperCase()],
  ];
  return lines.filter(([, v]) => v);
}
