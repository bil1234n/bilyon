"""ETHQR codes: right checksum, right fields, and other banks' codes are read without trusting them."""
from __future__ import annotations

from typing import Any

from apps.core import ethqr
from apps.merchants.models import Merchant, Payment
from tests.conftest import Api
from tests.test_merchants import shop, sk  # noqa: F401 (fixture)


def test_checksum_matches_the_published_vector() -> None:
    assert ethqr.crc16("123456789") == "29B1"  # CRC-16/CCITT-FALSE check value


def test_counter_code_and_payment_code(client: Api, shop: dict) -> None:  # noqa: F811
    m = Merchant.objects.get(short_code=shop["code"])
    c = ethqr.parse(ethqr.build(m))
    assert c is not None and c.fields["01"] == "11" and "54" not in c.fields and "28" not in c.fields
    assert (c.fields["52"], c.fields["53"], c.fields["58"], c.fields["59"]) == ("5812", "230", "ET", "Bob's Coffee")
    assert c.inner("26") == {"00": "app.bilyon", "01": shop["code"]}
    r = client.post("/v1/checkout/initialize", {"amount": 125_050, "currency": "ETB", "tx_ref": "q1"}, headers=sk(shop))
    p = Payment.objects.get(id=r.json()["id"])
    d = ethqr.parse(ethqr.build(m, p))
    assert d is not None and d.fields["54"] == "1250.50" and d.fields["01"] == "12"
    assert d.inner("26")["02"] == p.id.hex and d.inner("62")["05"] == p.ref_id


def test_other_apps_can_read_it_once_we_are_connected(shop: dict, settings: Any) -> None:  # noqa: F811
    settings.BILYON = {**settings.BILYON, "ETHQR_GUID": "a" * 32, "ETHQR_BIC": "BLYNETAA"}
    c = ethqr.parse(ethqr.build(Merchant.objects.get(short_code=shop["code"])))
    assert c is not None and c.inner("28") == {"00": "a" * 32, "01": "BLYNETAA", "02": shop["code"]}


def test_an_amharic_name_still_gives_a_valid_code(shop: dict) -> None:  # noqa: F811
    m = Merchant.objects.get(short_code=shop["code"])
    m.name = "ካልዲ ቡና"
    c = ethqr.parse(ethqr.build(m))
    assert c is not None and c.fields["59"] == f"Till {m.short_code}"


def test_damaged_codes_are_refused(shop: dict) -> None:  # noqa: F811
    good = ethqr.build(Merchant.objects.get(short_code=shop["code"]))
    assert ethqr.parse(good[:-1] + ("0" if good[-1] != "0" else "1")) is None
    assert ethqr.parse(good.replace(shop["code"], "999999", 1)) is None  # somebody else's till, old checksum
    for bad in ("", "0" * 40, "00020101", good + "00", "፩" * 30):
        assert ethqr.parse(bad) is None
