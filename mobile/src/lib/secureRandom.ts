/**
 * Has to be the first import of the app. React Native's engine has no `crypto.getRandomValues`, and the crypto
 * libraries look for it the moment they are loaded. Browsers and tests bring their own.
 */
import {NativeModules} from 'react-native';

const g = globalThis as unknown as {crypto?: {getRandomValues?: unknown}};
const mod = NativeModules.BilyonCurve as {random(n: number): number[]} | undefined;

if (!g.crypto?.getRandomValues && mod) {
  const getRandomValues = <T extends ArrayBufferView>(into: T): T => {
    new Uint8Array(into.buffer, into.byteOffset, into.byteLength).set(mod.random(into.byteLength));
    return into;
  };
  Object.defineProperty(globalThis, 'crypto', {value: {...g.crypto, getRandomValues}, configurable: true});
}
