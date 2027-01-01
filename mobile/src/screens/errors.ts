import {ApiError, NetworkError} from '../api/client';
import {formatMinor} from '../lib/money';

/** Turn API/network errors into short, human sentences. */
export function errorText(e: unknown): string {
  if (e instanceof NetworkError) {
    return 'You seem to be offline. Check your connection and try again.';
  }
  if (e instanceof ApiError) {
    const d = e.detail as Record<string, unknown>;
    switch (e.code) {
      case 'INSUFFICIENT_FUNDS':
        return `Not enough money (available ${formatMinor(Number(d.available ?? 0), String(d.currency ?? 'ETB'))}).`;
      case 'LIMIT_EXCEEDED':
        return d.limit === 'daily' && d.remaining !== undefined
          ? `This goes over your 24-hour limit. You can still send ${formatMinor(Number(d.remaining), String(d.currency))}.`
          : e.message;
      case 'USER_NOT_FOUND':
      case 'HANDLE_NOT_FOUND':
        return 'We couldn\'t find anyone with that handle.';
      case 'HANDLE_TAKEN':
        return 'That handle is taken. Try another one.';
      case 'FX_QUOTE_EXPIRED':
        return 'The rate lock expired. We\'ll fetch a fresh rate.';
      case 'WEBAUTHN_ASSERTION_FAILED':
      case 'WEBAUTHN_REGISTRATION_FAILED':
        return 'Your passkey couldn\'t be verified. Please try again.';
      case 'RATE_LIMITED':
        return 'Too many attempts. Wait a minute and try again.';
      case 'PIN_LOCKED': {
        const mins = Math.max(1, Math.ceil(Number(d.retry_after ?? 900) / 60));
        return `Too many wrong PINs. Try again in ${mins} minute${mins === 1 ? '' : 's'}.`;
      }
      case 'PIN_INVALID':
        return 'Wrong PIN.';
      case 'PIN_TOO_WEAK':
        return 'That PIN is too easy to guess. Avoid repeated digits, sequences and your phone number.';
      case 'OTP_WRONG':
        return `Wrong code.${d.attempts_remaining !== undefined ? ` ${d.attempts_remaining} tries left.` : ''}`;
      case 'OTP_TOO_SOON':
        return `Please wait ${d.retry_after ?? 30} seconds before asking for a new code.`;
      case 'COOLING_OFF':
        return 'Your PIN was reset recently, so large payments are paused for 24 hours. Smaller payments still work.';
      case 'MERCHANT_NOT_FOUND':
        return 'No merchant uses that short code. Check the number on the sign.';
      case 'PAYMENT_NOT_PENDING':
        return `This payment is already ${String(d.status ?? 'closed')}.`;
      case 'PAYMENT_EXPIRED':
        return 'This payment request expired. Ask the merchant for a new one.';
      case 'SESSION_REVOKED':
        return 'You were signed out. Please sign in again.';
      default:
        return e.message;
    }
  }
  if (e && typeof e === 'object' && 'code' in e && (e as {code: string}).code === 'CONFIRM_CANCELLED') {
    return 'Payment cancelled.';
  }
  if (e && typeof e === 'object' && 'code' in e && (e as {code: string}).code === 'USER_VERIFICATION_FAILED') {
    return 'Face or fingerprint not recognised.';
  }
  return e instanceof Error ? e.message : String(e);
}
