/** How bytes get from one phone to the other. NFC, Bluetooth and the browser demo all look the same from here. */
export type Medium = 'nfc' | 'ble' | 'demo';
export type Side = 'left' | 'right' | 'top' | 'bottom';

export interface TouchLink {
  readonly id: string;
  readonly medium: Medium;
  /** Send one message, get the other phone's answer. Rejects when the phones part. */
  exchange(message: Uint8Array, timeoutMs: number): Promise<Uint8Array>;
  /** False once the phones have parted. NFC links end within a few centimetres; Bluetooth ones last a little longer. */
  readonly alive: boolean;
  close(): void;
}

export interface RadioAvailability {
  /** This phone can answer a touch over NFC (Android). */
  nfcAnswer: boolean;
  /** This phone can read another phone over NFC. */
  nfcRead: boolean;
  bluetooth: boolean;
  /** Something the person can fix: NFC or Bluetooth switched off, permission missing. */
  problem: 'nfc_off' | 'bluetooth_off' | 'permission' | null;
}

export interface TouchRadio {
  /** Where the other phone is, if the radio knows (the browser demo does; real phones feel the bump). */
  readonly side?: Side;
  availability(): Promise<RadioAvailability>;
  /** Payee: be reachable, and answer each message. `onContact(false)` fires when the phones part. */
  listen(answer: (message: Uint8Array, linkId: string) => Promise<Uint8Array>, onContact?: (touching: boolean) => void):
    Promise<() => void>;
  /** Payer: look for a phone to pay. Called again for every new touch until stopped. */
  seek(onLink: (link: TouchLink) => void): Promise<() => void>;
}

/** Splits a message into frames that fit one NFC command or Bluetooth packet: [index, total, ...bytes]. */
export function toFrames(message: Uint8Array, size: number): Uint8Array[] {
  const room = size - 2;
  const total = Math.max(1, Math.ceil(message.length / room));
  if (total > 255) {
    throw new Error('Message too long for a touch');
  }
  return Array.from({length: total}, (_, i) => {
    const part = message.subarray(i * room, (i + 1) * room);
    const out = new Uint8Array(part.length + 2);
    out.set([i, total]);
    out.set(part, 2);
    return out;
  });
}

/** Puts frames back together; null until the last one is in. Frames must arrive in order. */
export class FrameBuffer {
  private parts: Uint8Array[] = [];

  push(frame: Uint8Array): Uint8Array | null {
    const index = frame[0] ?? 255;
    const total = frame[1] ?? 0;
    if (index === 0) {
      this.parts = [];
    }
    if (total === 0 || index !== this.parts.length || index >= total) {
      this.parts = [];
      throw new Error('Frame out of order');
    }
    this.parts.push(frame.slice(2));
    if (this.parts.length < total) {
      return null;
    }
    const size = this.parts.reduce((n, p) => n + p.length, 0);
    const out = new Uint8Array(size);
    let o = 0;
    for (const p of this.parts) {
      out.set(p, o);
      o += p.length;
    }
    this.parts = [];
    return out;
  }
}
