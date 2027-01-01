/**
 * NFC and Bluetooth, side by side (modules/bilyon-native: TouchModule.kt, BilyonTouch.swift).
 *
 * The payee's phone answers: over NFC by acting as a contactless card (Android, only while this screen is open), and
 * over Bluetooth by advertising a random id that changes for every request. The payer's phone reads: whichever way
 * reaches the other phone first wins. Bluetooth only counts when the signal says the phones are practically touching.
 */
import {NativeEventEmitter, PermissionsAndroid, Platform} from 'react-native';
import {b64u, fromB64u} from '../lib/bytes';
import {FramedLink, FrameResponder} from './frames';
import type {RadioAvailability, TouchLink, TouchRadio} from './radio';

export interface TouchNativeModule {
  availability(): Promise<RadioAvailability>;
  startListening(): Promise<boolean>;
  stopListening(): Promise<boolean>;
  /** Answer the packet that arrived as event `exchange`. */
  reply(exchange: string, data: string): void;
  startSeeking(): Promise<boolean>;
  stopSeeking(): Promise<boolean>;
  transceive(link: string, data: string): Promise<string>;
  closeLink(link: string): void;
}

interface FrameEvent {
  link: string;
  exchange: string;
  data: string;
  frameSize: number;
}

/** Without Bluetooth a touch still works over NFC, so on phones that have NFC a "no" costs nothing. Older Androids file
 *  Bluetooth under location; that is only worth asking for when there is no NFC. */
async function askForBluetooth(looking: boolean, hasNfc: boolean): Promise<void> {
  if (Platform.OS !== 'android') {
    return; // iOS asks by itself, in the words of Info.plist
  }
  const P = PermissionsAndroid.PERMISSIONS;
  if (Number(Platform.Version) >= 31) {
    await PermissionsAndroid.requestMultiple([P.BLUETOOTH_SCAN, P.BLUETOOTH_CONNECT, P.BLUETOOTH_ADVERTISE].filter(Boolean) as never);
  } else if (looking && !hasNfc && P.ACCESS_FINE_LOCATION) {
    await PermissionsAndroid.request(P.ACCESS_FINE_LOCATION);
  }
}

export class NativeTouchRadio implements TouchRadio {
  private readonly events: NativeEventEmitter;

  constructor(private readonly mod: TouchNativeModule) {
    this.events = new NativeEventEmitter(mod as never);
  }

  availability(): Promise<RadioAvailability> {
    return this.mod.availability();
  }

  async listen(answer: (m: Uint8Array, linkId: string) => Promise<Uint8Array>, onContact?: (touching: boolean) => void):
    Promise<() => void> {
    await askForBluetooth(false, true);
    const responder = new FrameResponder(answer);
    const subs = [
      this.events.addListener('BilyonTouchFrame', (e: FrameEvent) => {
        responder.onFrame(e.link, fromB64u(e.data), e.frameSize)
          .then(r => this.mod.reply(e.exchange, b64u(r)), () => this.mod.reply(e.exchange, ''));
      }),
      this.events.addListener('BilyonTouchContact', (e: {link: string; touching: boolean}) => {
        if (!e.touching) {
          responder.forget(e.link);
        }
        onContact?.(e.touching);
      }),
    ];
    await this.mod.startListening();
    return () => {
      subs.forEach(s => s.remove());
      void this.mod.stopListening();
    };
  }

  async seek(onLink: (link: TouchLink) => void): Promise<() => void> {
    const {nfcRead, problem} = await this.mod.availability();
    await askForBluetooth(true, nfcRead || problem === 'nfc_off');
    const gone = new Set<string>();
    const subs = [
      this.events.addListener('BilyonTouchLink', (e: {link: string; medium: 'nfc' | 'ble'; frameSize: number}) => {
        const mod = this.mod;
        onLink(new FramedLink({
          id: e.link, medium: e.medium, frameSize: e.frameSize,
          get alive() {
            return !gone.has(e.link);
          },
          transceive: async f => fromB64u(await mod.transceive(e.link, b64u(f))),
          close: () => mod.closeLink(e.link),
        }));
      }),
      this.events.addListener('BilyonTouchGone', (e: {link: string}) => gone.add(e.link)),
    ];
    await this.mod.startSeeking();
    return () => {
      subs.forEach(s => s.remove());
      void this.mod.stopSeeking();
    };
  }
}
