/**
 * Long messages over short packets. An NFC command or a Bluetooth packet holds a couple of hundred bytes, and only the
 * payer's side may start: it sends [index, total, ...bytes]; the payee answers [MORE] until the last one is in, then
 * the first piece of its answer; the payer fetches the rest with [NEXT, index].
 *
 * Doing this here keeps the native radios down to "send these bytes, give me the bytes that come back".
 */
import type {Medium, TouchLink} from './radio';
import {FrameBuffer, toFrames} from './radio';

const MORE = 0xfe;
const NEXT = 0xff;

export interface RawLink {
  readonly id: string;
  readonly medium: Medium;
  /** Largest packet this link can carry. */
  readonly frameSize: number;
  readonly alive: boolean;
  transceive(frame: Uint8Array): Promise<Uint8Array>;
  close(): void;
}

export class FramedLink implements TouchLink {
  constructor(private readonly raw: RawLink) {}

  get id(): string {
    return this.raw.id;
  }

  get medium(): Medium {
    return this.raw.medium;
  }

  get alive(): boolean {
    return this.raw.alive;
  }

  close(): void {
    this.raw.close();
  }

  async exchange(message: Uint8Array, timeoutMs: number): Promise<Uint8Array> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const late = new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new Error('The other phone took too long')), timeoutMs);
    });
    try {
      return await Promise.race([this.run(message), late]);
    } finally {
      clearTimeout(timer);
    }
  }

  private async run(message: Uint8Array): Promise<Uint8Array> {
    const frames = toFrames(message, this.raw.frameSize);
    let reply = new Uint8Array(0) as Uint8Array;
    for (const [i, frame] of frames.entries()) {
      reply = await this.raw.transceive(frame);
      if (i < frames.length - 1 && reply[0] !== MORE) {
        throw new Error('The other phone lost track');
      }
    }
    const buffer = new FrameBuffer();
    const total = reply[1] ?? 0;
    for (let i = 0; ; ) {
      const whole = buffer.push(reply);
      if (whole) {
        return whole;
      }
      i += 1;
      if (i >= total) {
        throw new Error('The other phone lost track');
      }
      reply = await this.raw.transceive(Uint8Array.of(NEXT, i));
    }
  }
}

/** The payee's half: feed it every packet that arrives; it returns the packet to answer with. */
export class FrameResponder {
  private readonly incoming = new Map<string, FrameBuffer>();
  private readonly answers = new Map<string, Uint8Array[]>();

  constructor(private readonly answer: (message: Uint8Array, linkId: string) => Promise<Uint8Array>) {}

  async onFrame(linkId: string, frame: Uint8Array, frameSize: number): Promise<Uint8Array> {
    if (frame[0] === NEXT) {
      return this.answers.get(linkId)?.[frame[1] ?? 0] ?? Uint8Array.of(0, 0);
    }
    const buffer = this.incoming.get(linkId) ?? new FrameBuffer();
    this.incoming.set(linkId, buffer);
    const message = buffer.push(frame);
    if (!message) {
      return Uint8Array.of(MORE);
    }
    const out = toFrames(await this.answer(message, linkId), frameSize);
    this.answers.set(linkId, out);
    return out[0] as Uint8Array;
  }

  forget(linkId: string): void {
    this.incoming.delete(linkId);
    this.answers.delete(linkId);
  }
}
