import QR from 'qrcode';
import React, {useMemo} from 'react';
import Svg, {Path, Rect} from 'react-native-svg';

/** QR code rendered as a single SVG path (one rect per dark module run), quiet zone included. */
export function QRCode({value, size = 220, color = '#0C3A2B', background = '#FFFFFF'}: {value: string; size?: number;
  color?: string; background?: string}): React.JSX.Element {
  const {d, count} = useMemo(() => {
    const m = QR.create(value, {errorCorrectionLevel: 'M'}).modules;
    const n = m.size;
    let path = '';
    for (let y = 0; y < n; y++) {
      let x = 0;
      while (x < n) {
        if (m.get(y, x)) {
          let run = 1;
          while (x + run < n && m.get(y, x + run)) {
            run++;
          }
          path += `M${x + 4} ${y + 4}h${run}v1h-${run}z`;
          x += run;
        } else {
          x++;
        }
      }
    }
    return {d: path, count: n + 8};
  }, [value]);
  return (
    <Svg width={size} height={size} viewBox={`0 0 ${count} ${count}`} accessibilityLabel={`QR code for ${value}`}>
      <Rect x={0} y={0} width={count} height={count} fill={background} rx={2} />
      <Path d={d} fill={color} />
    </Svg>
  );
}
