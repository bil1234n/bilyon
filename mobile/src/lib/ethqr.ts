/**
 * Ethiopia's shared QR codes (ETHQR, an EMVCo merchant code): fields of "id, length, value", closed by a checksum. The
 * server writes ours (backend/apps/core/ethqr.py); this reads anybody's.
 */
export interface EthQr {
  /** Set when the code belongs to a Bilyon business. */
  till?: string;
  paymentId?: string;
  name: string;
  /** Santim, if the code asks for a fixed amount. */
  amount?: number;
  reference?: string;
  /** The bank that issued it, when it isn't ours. */
  bank?: string;
}

const OURS = 'app.bilyon';

export function crc16(text: string): string {
  let crc = 0xffff;
  for (let i = 0; i < text.length; i++) {
    crc ^= text.charCodeAt(i) << 8;
    for (let k = 0; k < 8; k++) {
      crc = (crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1) & 0xffff;
    }
  }
  return crc.toString(16).toUpperCase().padStart(4, '0');
}

function split(text: string): Record<string, string> | null {
  const out: Record<string, string> = {};
  for (let i = 0; i < text.length;) {
    const head = /^(\d\d)(\d\d)/.exec(text.slice(i, i + 4));
    if (!head) {
      return null;
    }
    const [, tag, size] = head as unknown as [string, string, string];
    const value = text.slice(i + 4, i + 4 + Number(size));
    if (value.length !== Number(size) || tag in out) {
      return null;
    }
    out[tag] = value;
    i += 4 + value.length;
  }
  return out;
}

export function parseEthQr(raw: string): EthQr | null {
  const text = raw.trim();
  // eslint-disable-next-line no-control-regex
  if (text.length < 20 || text.length > 512 || /[^\x20-\x7e]/.test(text) || !text.startsWith('000201') ||
    text.slice(-8, -4) !== '6304' || crc16(text.slice(0, -4)) !== text.slice(-4).toUpperCase()) {
    return null;
  }
  const f = split(text);
  if (!f || f['58'] !== 'ET' || f['53'] !== '230') {
    return null;
  }
  const out: EthQr = {name: f['59'] ?? '', reference: split(f['62'] ?? '')?.['05']};
  const birr = /^(\d{1,10})(?:\.(\d{1,2}))?$/.exec(f['54'] ?? '');
  if (birr) {
    out.amount = Number(birr[1]) * 100 + Number((birr[2] ?? '').padEnd(2, '0'));
  }
  const ours = split(f['26'] ?? '');
  if (ours?.['00'] === OURS && /^\d{6}$/.test(ours['01'] ?? '')) {
    out.till = ours['01'];
    const id = /^([0-9a-f]{8})([0-9a-f]{4})([0-9a-f]{4})([0-9a-f]{4})([0-9a-f]{12})$/.exec(ours['02'] ?? '');
    if (id) {
      out.paymentId = id.slice(1).join('-');
    }
    return out;
  }
  for (let tag = 26; tag <= 51; tag++) {
    const bank = split(f[String(tag)] ?? '')?.['01'];
    if (bank) {
      return {...out, bank};
    }
  }
  return {...out, bank: 'another bank'};
}
