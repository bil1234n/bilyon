/* eslint-env jest */
jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-passkey', () => ({Passkey: {isSupported: () => false}}));
jest.mock('react-native-vision-camera', () => {
  const R = require('react');
  const {View} = require('react-native');
  return {
    Camera: (p: Record<string, unknown>) => R.createElement(View, {testID: p.testID ?? 'camera'}),
    useCameraDevice: () => ({id: 'back', hasTorch: true}),
    useCameraPermission: () => ({hasPermission: true, requestPermission: jest.fn(async () => true)}),
    useCodeScanner: (cfg: unknown) => {
      (globalThis as Record<string, unknown>).__codeScanner = cfg; // tests trigger scans through this
      return cfg;
    },
  };
});
jest.mock('react-native-image-picker', () => ({
  launchCamera: jest.fn(async () => ({assets: [{base64: 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB', type: 'image/png',
    uri: 'file:///id.png'}]})),
  launchImageLibrary: jest.fn(async () => ({didCancel: true})),
}));
