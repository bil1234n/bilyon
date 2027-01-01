/** react-native-vision-camera for the browser: the webcam, with QR codes read by jsQR. */
import jsQR from 'jsqr';
import React, {useEffect, useRef, useState} from 'react';

interface ScannerConfig {
  onCodeScanned(codes: {value: string}[]): void;
}

export const useCameraDevice = (): {hasTorch: boolean} | null =>
  (typeof navigator !== 'undefined' && navigator.mediaDevices?.getUserMedia ? {hasTorch: false} : null);

export function useCameraPermission(): {hasPermission: boolean; requestPermission(): Promise<boolean>} {
  const [ok, setOk] = useState(false);
  return {hasPermission: ok, requestPermission: async () => {
    try {
      (await navigator.mediaDevices.getUserMedia({video: true})).getTracks().forEach(t => t.stop());
      setOk(true);
      return true;
    } catch {
      return false;
    }
  }};
}

export const useCodeScanner = (c: ScannerConfig): ScannerConfig => c;

export function Camera({isActive, codeScanner}: {isActive: boolean; codeScanner: ScannerConfig}): React.JSX.Element {
  const video = useRef<HTMLVideoElement>(null);
  const latest = useRef(codeScanner);
  latest.current = codeScanner;
  useEffect(() => {
    if (!isActive) {
      return;
    }
    let stream: MediaStream | null = null;
    let stopped = false;
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d', {willReadFrequently: true});
    navigator.mediaDevices.getUserMedia({video: {facingMode: 'environment', width: {ideal: 1280}}}).then(s => {
      if (stopped || !video.current) {
        s.getTracks().forEach(t => t.stop());
        return;
      }
      stream = s;
      video.current.srcObject = s;
      void video.current.play();
    }).catch(() => undefined);
    const timer = setInterval(() => {
      const v = video.current;
      if (!v || !ctx || !v.videoWidth) {
        return;
      }
      canvas.width = v.videoWidth;
      canvas.height = v.videoHeight;
      ctx.drawImage(v, 0, 0);
      const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
      const code = jsQR(img.data, img.width, img.height, {inversionAttempts: 'dontInvert'});
      if (code?.data) {
        latest.current.onCodeScanned([{value: code.data}]);
      }
    }, 180);
    return () => {
      stopped = true;
      clearInterval(timer);
      stream?.getTracks().forEach(t => t.stop());
    };
  }, [isActive]);
  return <video ref={video} muted playsInline style={{position: 'absolute', inset: 0, width: '100%', height: '100%',
    objectFit: 'cover'}} />;
}
