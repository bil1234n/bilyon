/** Small helpers for money in from outside and out to banks. */
/** The fee the server will add: rounded up to a whole birr. */
export function topUpFee(amount: number, bps: number): number {
  return Math.ceil((amount * bps) / 1_000_000) * 100;
}

/** 1000123456789 -> 1000 1234 5678 9 (never broken over two lines), so it's easy to compare with a bank book. */
export function groupDigits(account: string): string {
  return account.replace(/\D/g, '').replace(/(\d{4})(?=\d)/g, '$1\u00A0');
}
