/** localStorage, namespaced per phone (?phone=a / ?phone=b) so two apps can run side by side in one browser. */
const ns = `bilyon:${new URLSearchParams(location.search).get('phone') ?? 'main'}:`;
const mem = new Map<string, string>();
const store = (() => {
  try {
    localStorage.setItem(`${ns}probe`, '1');
    localStorage.removeItem(`${ns}probe`);
    return localStorage;
  } catch {
    return null;
  }
})();
export default {
  getItem: async (k: string) => (store ? store.getItem(ns + k) : mem.get(k) ?? null),
  setItem: async (k: string, v: string) => (store ? store.setItem(ns + k, v) : void mem.set(k, v)),
  removeItem: async (k: string) => (store ? store.removeItem(ns + k) : void mem.delete(k)),
};
