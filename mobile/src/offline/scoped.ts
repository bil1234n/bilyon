import type {KeyValueStore} from './types';

/** Keeps each account's offline money, keys and queue apart when several people use one phone. */
export function scopedStore(store: KeyValueStore, userId: string): KeyValueStore {
  const k = (key: string): string => `u.${userId}.${key}`;
  return {
    getItem: key => store.getItem(k(key)),
    setItem: (key, value) => store.setItem(k(key), value),
    removeItem: key => store.removeItem(k(key)),
  };
}
