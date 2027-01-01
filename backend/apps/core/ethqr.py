"""ETHQR: Ethiopia's shared QR format (National Bank of Ethiopia, "Interoperable QR Standard"), an EMVCo merchant code.

A code is a chain of fields: two digits of id, two of length, then the value; some values are chains themselves. The
last field is a CRC over everything before it.

A Bilyon code always carries our own account field (26: "app.bilyon", the till number and, for one payment, its id), so
the Bilyon app can pay it today. Field 28 is the one other banks' apps read: it is filled in once this server has its
identifiers from the national payment system (BILYON_ETHQR_GUID and BILYON_ETHQR_BIC).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from django.conf import settings

if TYPE_CHECKING:
    from apps.merchants.models import Merchant, Payment

OURS = "app.bilyon"
BIRR = "230"
MAX_LENGTH = 512
# What a shop sells, as a merchant category code (ISO 18245)
CATEGORY = {"retail": "5399", "food": "5812", "transport": "4121", "utilities": "4900", "services": "7299",
            "online": "5969", "other": "5999"}


def crc16(text: str) -> str:
    """CRC-16/CCITT-FALSE, four capital hex digits."""
    crc = 0xFFFF
    for byte in text.encode("ascii"):
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return f"{crc:04X}"


def _field(tag: str, value: str) -> str:
    if not value:
        return ""
    if len(value) > 99:
        raise ValueError(f"field {tag} is too long")
    return f"{tag}{len(value):02d}{value}"


def _plain(text: str, most: int, otherwise: str) -> str:
    """Names in these codes are plain ASCII. An Amharic name falls back to `otherwise`."""
    flat = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    flat = re.sub(r"\s+", " ", re.sub(r"[^\x20-\x7e]", "", flat)).strip()
    return (flat if len(flat) >= 2 else otherwise)[:most].strip()


def build(m: Merchant, payment: Payment | None = None, city: str = "Addis Ababa") -> str:
    """The code for a shop's counter, or (with `payment`) for one amount that can be paid once."""
    cfg = settings.BILYON
    ours = _field("00", OURS) + _field("01", m.short_code) + (_field("02", payment.id.hex) if payment else "")
    shared = ""
    if cfg["ETHQR_GUID"] and cfg["ETHQR_BIC"]:
        shared = _field("00", cfg["ETHQR_GUID"]) + _field("01", cfg["ETHQR_BIC"]) + _field("02", m.short_code)
    more = _field("05", payment.ref_id if payment else "") + _field("07", m.short_code) + _field("08", "Purchase") \
        + _field("10", m.tax_id)
    text = "".join([
        _field("00", "01"), _field("01", "12" if payment else "11"), _field("26", ours), _field("28", shared),
        _field("52", CATEGORY.get(m.category, "5999")), _field("53", BIRR),
        _field("54", f"{payment.amount // 100}.{payment.amount % 100:02d}" if payment else ""), _field("58", "ET"),
        _field("59", _plain(m.name, 25, f"Till {m.short_code}")), _field("60", _plain(city, 15, "Ethiopia")),
        _field("62", more), "6304"])
    text += crc16(text)
    if len(text) > MAX_LENGTH:
        raise ValueError("the code is too long")
    return text


@dataclass(frozen=True)
class Code:
    fields: dict[str, str] = field(default_factory=dict)

    def inner(self, tag: str) -> dict[str, str]:
        return split(self.fields.get(tag, "")) or {}


def split(text: str) -> dict[str, str] | None:
    out, i = {}, 0
    while i < len(text):
        tag, size = text[i:i + 2], text[i + 2:i + 4]
        if not (tag.isdigit() and size.isdigit()) or i + 4 + int(size) > len(text) or tag in out:
            return None
        out[tag] = text[i + 4:i + 4 + int(size)]
        i += 4 + int(size)
    return out


def parse(text: str) -> Code | None:
    """None unless it is a well-formed code whose checksum is right."""
    if not text.isascii() or not 20 <= len(text) <= MAX_LENGTH or text[-8:-4] != "6304" or crc16(text[:-4]) != text[-4:].upper():
        return None
    fields = split(text)
    if not fields or fields.get("00") != "01" or fields.get("58") != "ET":
        return None
    return Code(fields)
