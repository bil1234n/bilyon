import {useCallback, useEffect, useState} from 'react';
import type {OfflineWallet} from '../../offline/wallet';
import {useApp} from '../../state/AppContext';
import {errorText} from '../errors';

/** Opens the offline money on this phone. `bump()` redraws after something in it changed. */
export function useOfflineWallet(): {wallet: OfflineWallet | null; error: string | null; retry(): void; bump(): void} {
  const {offline} = useApp();
  const [wallet, setWallet] = useState<OfflineWallet | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [, redraw] = useState(0);
  const retry = useCallback(() => {
    setError(null);
    offline().then(w => {
      setWallet(w);
      void w.refresh().then(() => redraw(n => n + 1)).catch(() => undefined);
    }).catch(e => setError(errorText(e)));
  }, [offline]);
  useEffect(retry, [retry]);
  return {wallet, error, retry, bump: useCallback(() => redraw(n => n + 1), [])};
}
