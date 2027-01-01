export const Passkey = {isSupported: () => false, create: async () => Promise.reject(new Error('unavailable')),
  get: async () => Promise.reject(new Error('unavailable'))};
