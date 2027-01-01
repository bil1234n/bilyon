/** Runtime permissions, asked for at the moment they are needed and never at start-up. */
import {Permission, PermissionsAndroid, Platform} from 'react-native';

/** Used only to find who is at the same table when people shake their phones together. iOS asks in the module itself. */
export async function askLocation(): Promise<boolean> {
  if (Platform.OS !== 'android') {
    return true;
  }
  const r = await PermissionsAndroid.request(PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION as Permission, {
    title: 'Find the people at your table',
    message: 'Bilyon uses your location once, to match phones that are shaken together. It is not kept.',
    buttonPositive: 'OK', buttonNegative: 'Not now'});
  return r === PermissionsAndroid.RESULTS.GRANTED;
}
