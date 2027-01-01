"""Geohash encode/decode/neighbours (no external deps)."""
from __future__ import annotations

_BASE32 = "0123456789bcdefghjkmnpqrstuvwxyz"
_DECODE = {c: i for i, c in enumerate(_BASE32)}


def encode(lat: float, lon: float, precision: int = 7) -> str:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("lat/lon out of range")
    lat_rng, lon_rng = [-90.0, 90.0], [-180.0, 180.0]
    out, bits, ch, even = [], 0, 0, True
    while len(out) < precision:
        rng, val = (lon_rng, lon) if even else (lat_rng, lat)
        mid = (rng[0] + rng[1]) / 2
        if val >= mid:
            ch = (ch << 1) | 1
            rng[0] = mid
        else:
            ch <<= 1
            rng[1] = mid
        even = not even
        bits += 1
        if bits == 5:
            out.append(_BASE32[ch])
            bits, ch = 0, 0
    return "".join(out)


def decode(gh: str) -> tuple[float, float, float, float]:
    """Returns (lat, lon, lat_err, lon_err) for the cell centre."""
    lat_rng, lon_rng = [-90.0, 90.0], [-180.0, 180.0]
    even = True
    for c in gh.lower():
        if c not in _DECODE:
            raise ValueError(f"invalid geohash char {c!r}")
        v = _DECODE[c]
        for shift in range(4, -1, -1):
            rng = lon_rng if even else lat_rng
            mid = (rng[0] + rng[1]) / 2
            if (v >> shift) & 1:
                rng[0] = mid
            else:
                rng[1] = mid
            even = not even
    return ((lat_rng[0] + lat_rng[1]) / 2, (lon_rng[0] + lon_rng[1]) / 2,
            (lat_rng[1] - lat_rng[0]) / 2, (lon_rng[1] - lon_rng[0]) / 2)


def neighbours(gh: str) -> set[str]:
    """The cell itself plus its 8 neighbours (handles the antimeridian; clamps at the poles)."""
    lat, lon, dlat, dlon = decode(gh)
    out: set[str] = set()
    for i in (-1, 0, 1):
        for j in (-1, 0, 1):
            nlat = lat + 2 * dlat * i
            if nlat > 90 or nlat < -90:
                continue
            nlon = lon + 2 * dlon * j
            if nlon > 180:
                nlon -= 360
            elif nlon < -180:
                nlon += 360
            out.add(encode(nlat, nlon, len(gh)))
    return out
