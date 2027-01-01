import {createNavigationContainerRef} from '@react-navigation/native';
import type {MainStackParams} from './types';

/** For things that open a screen from outside one: live events, scanned links. */
export const navigationRef = createNavigationContainerRef<MainStackParams>();
