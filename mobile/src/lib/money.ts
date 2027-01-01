export const MINOR_UNITS: Record<string, number> = {
  USD: 2, EUR: 2, GBP: 2, KES: 2, ETB: 2, NGN: 2, INR: 2, JPY: 0,
};

export const CURRENCIES = Object.keys(MINOR_UNITS);

const SYMBOLS: Record<string, string> = {ETB: 'Br', USD: '$', EUR: '€', GBP: '£', JPY: '¥', INR: '₹', NGN: '₦'};

/** "Br" for birr, "$" for dollars, the code itself for anything without a common sign. */
export const currencySymbol = (currency: string): string => SYMBOLS[currency] ?? currency;

/** Integer minor units -> "1,234.56" with no floating-point rounding. */
export function formatMinor(amount: number, currency: string): string {
  const exp = MINOR_UNITS[currency] ?? 2;
  const neg = amount < 0;
  const digits = Math.abs(Math.trunc(amount)).toString().padStart(exp + 1, '0');
  const whole = digits.slice(0, digits.length - exp) || '0';
  const frac = exp ? '.' + digits.slice(-exp) : '';
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const sym = SYMBOLS[currency];
  // A word-like sign needs a space ("Br 120.00"); it is non-breaking so an amount never wraps away from it.
  const body = sym ? `${sym}${/[A-Za-z]$/.test(sym) ? '\u00A0' : ''}${grouped}${frac}` : `${grouped}${frac} ${currency}`;
  return neg ? `-${body}` : body;
}

/** The same amount without ".00", for buttons and coins where every millimetre counts. */
export function formatShort(amount: number, currency: string): string {
  return formatMinor(amount, currency).replace(/\.00(?=$| )/, '');
}

/** "12.5" -> 1250 (USD). Rejects more precision than the currency allows instead of rounding silently. */
export function parseMajor(input: string, currency: string): number {
  const exp = MINOR_UNITS[currency];
  if (exp === undefined) {
    throw new Error(`Unsupported currency ${currency}`);
  }
  const s = input.trim().replace(/,/g, '');
  const m = /^(\d+)(?:\.(\d*))?$/.exec(s);
  if (!m) {
    throw new Error('Enter a valid amount');
  }
  const frac = m[2] ?? '';
  if (frac.length > exp) {
    throw new Error(`${currency} supports at most ${exp} decimal places`);
  }
  const value = Number(m[1]) * 10 ** exp + Number(frac.padEnd(exp, '0') || '0');
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw new Error('Amount must be positive');
  }
  return value;
}
