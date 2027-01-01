/** Browsers have no NFC or Bluetooth peripheral mode; channelRadio.ts stands in. */
export type {TouchNativeModule} from './nativeRadio';

export class NativeTouchRadio {
  constructor() {
    throw new Error('Not available in a browser');
  }
}
