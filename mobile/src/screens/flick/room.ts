/** One throw, seen from either phone: who is there, where the coin is, and why it stopped if it did. */
import {useCallback, useEffect, useRef, useState} from 'react';
import {GestureState, GestureSync, TERMINAL} from '../../gestures/GestureSync';
import {useApp} from '../../state/AppContext';

export interface Room {
  state: GestureState;
  /** The other phone is in the room right now (what the payer waits for). */
  theyAreHere: boolean;
  /** Our own line to the server. */
  online: boolean;
  /** Why it ended, once it has ended without money moving. */
  why: string | null;
  /** The server said no to the last thing we tried. */
  refused: {code: string; message: string; n: number} | null;
  send(state: GestureState, payload?: Record<string, unknown>): void;
  /** End it, and say why on this phone. */
  stop(why: string): void;
}

export function useRoom(id: string): Room {
  const {api, hardware, refresh, session} = useApp();
  const app = useRef({hardware, refresh, me: session?.user.id});
  app.current = {hardware, refresh, me: session?.user.id};
  const sync = useRef<GestureSync | null>(null);
  const [state, setState] = useState<GestureState>('CREATED');
  const [theyAreHere, setHere] = useState(false);
  const [online, setOnline] = useState(false);
  const [why, setWhy] = useState<string | null>(null);
  const [refused, setRefused] = useState<Room['refused']>(null);

  useEffect(() => {
    const s = new GestureSync({baseWsUrl: api.wsBase, sessionId: id, ticket: () => api.socketTicket()}, {
      onState: e => {
        setState(e.state);
        if (e.state === 'CAUGHT') {
          void app.current.refresh();
        } else if (e.state === 'ABORTED') {
          app.current.hardware.haptics.play('error');
          setWhy(w => w ?? String(e.payload.reason ?? ''));
        }
      },
      onSnapshot: snap => {
        setState(snap.state);
        setHere(snap.receiver_here);
        if (snap.state === 'ABORTED') {
          setWhy(w => w ?? snap.reason ?? '');
        }
      },
      onConnection: c => setOnline(c === 'open'),
      onPeer: (ev, who) => who !== app.current.me && setHere(ev !== 'disconnected'),
      onError: (code, message) => {
        if (code === 'GESTURE_NOT_FOUND' || code === 'GESTURE_FORBIDDEN') {
          setState('ABORTED');
          setWhy(w => w ?? code);
        } else if (code !== 'GESTURE_TERMINAL') { // the state itself tells that story
          setRefused(r => ({code, message, n: (r?.n ?? 0) + 1}));
        }
      },
    });
    sync.current = s;
    s.connect();
    return () => {
      // Leaving the screen before the coin does: tell the other phone, so nobody waits for nothing.
      if (s.state === 'CREATED' || s.state === 'LOCKED') {
        s.transition('ABORTED', {reason: 'USER_ABORT'});
      }
      s.close();
    };
  }, [id, api]);

  const send = useCallback((to: GestureState, payload: Record<string, unknown> = {}) => sync.current?.transition(to, payload), []);
  const stop = useCallback((reason: string) => {
    setWhy(w => w ?? reason);
    if (sync.current && !TERMINAL.has(sync.current.state)) {
      sync.current.transition('ABORTED', {reason: 'USER_ABORT'});
    }
  }, []);
  return {state, theyAreHere, online, why, refused, send, stop};
}
