import type {DeviceSignals} from '../native/types';
import type {IconName} from '../ui/Icon';

/** What to call it, and which icon, on this phone. */
export function biometricName(s: DeviceSignals | null): {word: string; icon: IconName} {
  return s?.biometrics === 'face' ? {word: 'face', icon: 'face'} : {word: 'fingerprint', icon: 'fingerprint'};
}
