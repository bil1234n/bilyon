/** The camera window every QR scan uses. Reads codes on the phone; nothing is recorded or sent anywhere. */
import {useIsFocused} from '@react-navigation/native';
import React, {useEffect, useRef, useState} from 'react';
import {Linking, StyleSheet, View} from 'react-native';
import {Camera, useCameraDevice, useCameraPermission, useCodeScanner} from 'react-native-vision-camera';
import {EmptyState, IconButton} from './components';
import {useTheme} from './theme';

export function Scanner({onCode, height = 340}: {/** Return true to stop scanning. */ onCode(value: string): boolean;
  height?: number}): React.JSX.Element {
  const t = useTheme();
  const focused = useIsFocused();
  const device = useCameraDevice('back');
  const {hasPermission, requestPermission} = useCameraPermission();
  const [torch, setTorch] = useState(false);
  const handled = useRef(false);
  const last = useRef('');

  useEffect(() => {
    if (!hasPermission) {
      void requestPermission();
    }
  }, [hasPermission, requestPermission]);

  const scanner = useCodeScanner({
    codeTypes: ['qr'],
    onCodeScanned: codes => {
      const v = codes[0]?.value;
      if (v && !handled.current && v !== last.current) {
        last.current = v; // a wrong code is reported once, not thirty times a second
        handled.current = onCode(v);
      }
    },
  });

  return (
    <View style={{height, borderRadius: t.radius.xl, overflow: 'hidden', backgroundColor: hasPermission && device
      ? '#06251A' : t.c.surfaceAlt, justifyContent: 'center'}}>
      {device && hasPermission ? (
        <>
          <Camera style={StyleSheet.absoluteFill} device={device} isActive={focused && !handled.current}
                  codeScanner={scanner} torch={torch ? 'on' : 'off'} testID="scan-camera" />
          <View pointerEvents="none" style={{position: 'absolute', alignSelf: 'center', width: height * 0.64,
            height: height * 0.64, borderRadius: 26, borderWidth: 4, borderColor: t.c.primary}} />
          {device.hasTorch ? (
            <View style={{position: 'absolute', right: 14, bottom: 14}}>
              <IconButton icon="bolt" label={torch ? 'Turn off light' : 'Turn on light'} tone="hero"
                          onPress={() => setTorch(x => !x)} />
            </View>
          ) : null}
        </>
      ) : (
        <EmptyState icon="scan" title={hasPermission ? 'No camera available' : 'Allow camera access'}
                    message={hasPermission ? 'Enter the code by hand instead.'
                      : 'Bilyon uses the camera only to read QR codes. Nothing is recorded.'}
                    action={hasPermission ? undefined : 'Open settings'}
                    onAction={hasPermission ? undefined : () => void Linking.openSettings()} />
      )}
    </View>
  );
}
