/**
 * What the phone says out loud when money arrives, so a shopkeeper with full hands knows they've been paid. It is our
 * answer to the soundbox: the phone itself speaks, and only after the payment's signatures have been checked, so a
 * fake "payment sent" screenshot stays silent.
 */
export type SpeechLanguage = 'en' | 'am';

const ONES = ['', 'አንድ', 'ሁለት', 'ሦስት', 'አራት', 'አምስት', 'ስድስት', 'ሰባት', 'ስምንት', 'ዘጠኝ'];
const TENS = ['', 'አስር', 'ሃያ', 'ሰላሳ', 'አርባ', 'ሃምሳ', 'ስልሳ', 'ሰባ', 'ሰማንያ', 'ዘጠና'];

function under100(n: number): string {
  const [t, o] = [Math.floor(n / 10), n % 10];
  if (t === 1 && o) {
    return `አስራ ${ONES[o]}`;
  }
  return [TENS[t], ONES[o]].filter(Boolean).join(' ');
}

function under1000(n: number): string {
  const h = Math.floor(n / 100);
  return [h ? `${ONES[h]} መቶ` : '', under100(n % 100)].filter(Boolean).join(' ');
}

/** 1250 -> "አንድ ሺህ ሁለት መቶ ሃምሳ". Speech engines read Amharic words well but often stumble over digits. */
export function amharicNumber(n: number): string {
  if (!Number.isSafeInteger(n) || n < 0) {
    throw new Error('Whole numbers only');
  }
  if (n === 0) {
    return 'ዜሮ';
  }
  const parts: string[] = [];
  const million = Math.floor(n / 1_000_000);
  const thousand = Math.floor((n % 1_000_000) / 1000);
  if (million) {
    parts.push(`${amharicNumber(million)} ሚሊዮን`);
  }
  if (thousand) {
    parts.push(`${under1000(thousand)} ሺህ`);
  }
  if (n % 1000) {
    parts.push(under1000(n % 1000));
  }
  return parts.join(' ');
}

/** "120 birr received" / "አንድ መቶ ሃያ ብር ተቀብለዋል". Amounts are in minor units. */
export function paidSentence(amount: number, currency: string, lang: SpeechLanguage): string {
  const whole = Math.floor(amount / 100);
  const cents = amount % 100;
  if (lang === 'am' && currency === 'ETB') {
    return `${amharicNumber(whole)} ብር${cents ? ` ከ${amharicNumber(cents)} ሳንቲም` : ''} ተቀብለዋል`;
  }
  const unit = currency === 'ETB' ? 'birr' : currency.split('').join(' ');
  return `${whole.toLocaleString('en-US')} ${unit}${cents ? ` and ${cents} cents` : ''} received`;
}
