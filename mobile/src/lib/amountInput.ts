/**
 * Keypad amount entry as a pure reducer over a display string ("0", "12", "12.5"), currency-aware:
 * never more decimals than the currency allows, no leading zeros, bounded length. `toMinor` converts the
 * display string to integer minor units without floating point.
 */
import {MINOR_UNITS} from './money';

export type AmountKey = '0' | '1' | '2' | '3' | '4' | '5' | '6' | '7' | '8' | '9' | '.' | 'back';

const MAX_INTEGER_DIGITS = 9;

export function pressKey(current: string, key: AmountKey, currency: string): string {
  const exp = MINOR_UNITS[currency] ?? 2;
  if (key === 'back') {
    const next = current.slice(0, -1);
    return next === '' || next === '-' ? '0' : next;
  }
  if (key === '.') {
    if (exp === 0 || current.includes('.')) {
      return current;
    }
    return `${current}.`;
  }
  const [int, frac] = current.split('.');
  if (frac !== undefined) {
    return frac.length >= exp ? current : `${current}${key}`;
  }
  if (int === '0') {
    return key;
  }
  return (int ?? '').length >= MAX_INTEGER_DIGITS ? current : `${current}${key}`;
}

export function toMinor(display: string, currency: string): number {
  const exp = MINOR_UNITS[currency] ?? 2;
  const [int = '0', frac = ''] = display.split('.');
  return Number(int) * 10 ** exp + Number((frac + '0'.repeat(exp)).slice(0, exp) || '0');
}

/** The other way: 4550 -> "45.5", as if it had been typed. */
export function fromMinor(minor: number, currency: string): string {
  const exp = MINOR_UNITS[currency] ?? 2;
  const digits = String(minor).padStart(exp + 1, '0');
  const frac = exp ? digits.slice(-exp).replace(/0+$/, '') : '';
  return `${exp ? digits.slice(0, -exp) : digits}${frac ? `.${frac}` : ''}`;
}

/** "1234.5" -> "1,234.5" for display while typing (keeps a trailing dot/zeros the user typed). */
export function groupDisplay(display: string): string {
  const [int = '0', frac] = display.split('.');
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return frac === undefined ? grouped : `${grouped}.${frac}`;
}
