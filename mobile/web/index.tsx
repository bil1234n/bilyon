import {AppRegistry} from 'react-native';
import App from '../src/App';
import {navigationRef} from '../src/navigation/ref';

/** Airplane mode for the two-phone page: this copy of the app really loses its network. */
const realFetch = window.fetch.bind(window);
const RealSocket = window.WebSocket;
const open = new Set<WebSocket>();
let airplane = false;
window.fetch = (...a: Parameters<typeof fetch>) => (airplane ? Promise.reject(new TypeError('Airplane mode')) : realFetch(...a));
window.WebSocket = class extends RealSocket {
  constructor(url: string | URL, protocols?: string | string[]) {
    super(airplane ? 'ws://127.0.0.1:1' : url, protocols);
    open.add(this);
    this.addEventListener('close', () => open.delete(this));
  }
} as typeof WebSocket;
window.addEventListener('message', e => {
  if (e.origin === window.location.origin && (e.data as {bilyon?: string})?.bilyon === 'airplane') {
    airplane = !!(e.data as {on: boolean}).on;
    if (airplane) {
      open.forEach(s => s.close());
    }
  }
});

if (window.location.port === '8081') { // development server only: lets the screenshot script open any screen
  (window as unknown as {go: unknown}).go = (name: never, params: never) => navigationRef.navigate(name, params);
}

AppRegistry.registerComponent('BilyonMobile', () => App);
AppRegistry.runApplication('BilyonMobile', {rootTag: document.getElementById('root')});
