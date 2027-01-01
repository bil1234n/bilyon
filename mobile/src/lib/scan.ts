/**
 * What a scanned QR code (or pasted link) means in Bilyon. Pure function: unit-tested, no camera needed.
 *
 * Understood:
 *   bilyon://pay/@handle                         -> send to a person (their "My code" QR)
 *   bilyon://pay/merchant/123456, 6-digit till   -> buy goods from a merchant
 *   bilyon://checkout/<uuid>, https://…/checkout/<uuid>          -> merchant checkout
 *   bilyon://link/<slug>, https://…/l/<slug>                     -> merchant payment link
 *   bilyon://invoice/<uuid>, https://…/i/<uuid>                  -> invoice
 *   bilyon://subscribe/<uuid>                                    -> subscription plan
 *   bilyon://claim/<uuid>#secret, https://…/l/<uuid>#secret      -> money someone sent as a link
 *   bilyon://web-login/<uuid>                                    -> sign in to the website with this phone
 *   bilyon-offline:o:<data>                                      -> pay the phone showing this, without internet
 *   an ETHQR code with our field in it (lib/ethqr.ts)            -> the till or checkout it names
 */
import {parseEthQr} from './ethqr';

export type ScanTarget =
  | {screen: 'Send'; params: {handle: string}}
  | {screen: 'PayMerchant'; params: {shortCode: string}}
  | {screen: 'Checkout'; params: {id: string}}
  | {screen: 'PayLink'; params: {slug: string}}
  | {screen: 'Invoice'; params: {id: string}}
  | {screen: 'Subscribe'; params: {planId: string}}
  | {screen: 'Claim'; params: {id: string; secret: string}}
  | {screen: 'WebLogin'; params: {id: string}}
  | {screen: 'Touch'; params: {offer: string}};

const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';

/** First capture group of `re` in `s`, or null. */
function cap(re: RegExp, s: string): string | null {
  const m = re.exec(s);
  return m?.[1] ?? null;
}

export function parseScan(raw: string): ScanTarget | null {
  const text = (raw || '').trim();
  if (/^\d{6}$/.test(text)) {
    return {screen: 'PayMerchant', params: {shortCode: text}};
  }
  if (/^bilyon-offline:o:[A-Za-z0-9_-]{100,}$/.test(text)) {
    return {screen: 'Touch', params: {offer: text}};
  }
  const shared = parseEthQr(text);
  if (shared?.paymentId) {
    return {screen: 'Checkout', params: {id: shared.paymentId}};
  }
  if (shared?.till) {
    return {screen: 'PayMerchant', params: {shortCode: shared.till}};
  }
  const m = /^(?:bilyon:\/\/|https?:\/\/[^/\s]+\/)([^?#\s]*)(?:\?[^#]*)?(?:#(.*))?$/i.exec(text);
  if (!m) {
    return null;
  }
  const path = (m[1] ?? '').replace(/\/+$/, '');
  const frag = m[2] ?? '';
  const isApp = /^bilyon:\/\//i.test(text);
  const uuidAt = (prefix: string): string | null => cap(new RegExp(`^(?:${prefix})\\/(${UUID})$`, 'i'), path);
  let v: string | null;
  if (isApp && (v = cap(/^pay\/merchant\/(\d{6})$/, path))) {
    return {screen: 'PayMerchant', params: {shortCode: v}};
  }
  if (isApp && (v = cap(/^pay\/@?([A-Za-z0-9_]{3,30})$/, path))) {
    return {screen: 'Send', params: {handle: v.toLowerCase()}};
  }
  if ((v = uuidAt('checkout'))) {
    return {screen: 'Checkout', params: {id: v.toLowerCase()}};
  }
  if ((v = uuidAt('claim|l')) && frag.length >= 16) {
    return {screen: 'Claim', params: {id: v.toLowerCase(), secret: frag}};
  }
  if ((v = cap(/^(?:link|l)\/([A-Za-z0-9_-]{4,12})$/, path))) {
    return {screen: 'PayLink', params: {slug: v}};
  }
  if ((v = uuidAt('invoice|i'))) {
    return {screen: 'Invoice', params: {id: v.toLowerCase()}};
  }
  if (isApp && (v = uuidAt('web-login'))) {
    return {screen: 'WebLogin', params: {id: v.toLowerCase()}};
  }
  if (isApp && (v = uuidAt('subscribe'))) {
    return {screen: 'Subscribe', params: {planId: v.toLowerCase()}};
  }
  return null;
}
