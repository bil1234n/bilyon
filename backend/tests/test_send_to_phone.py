"""Paying a phone number: people who have Bilyon, and people who don't have it yet."""
from __future__ import annotations

import re

import pytest

from apps.accounts import phone as phone_auth
from tests.softphone import SoftPhone

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def sms():
    sent: list[tuple[str, str]] = []
    phone_auth.set_sms_sender(lambda to, message: sent.append((to, message)))
    yield sent
    phone_auth.set_sms_sender(None)


def _abebe() -> SoftPhone:
    p = SoftPhone("0911223344")
    p.signup("abebe", name="Abebe Kebede")
    p.fund("ETB", 500_000)
    return p


def _send(p: SoftPhone, number: str, amount: int = 50_000, key: str = "invite-1"):
    return p.confirmed("POST", "/v1/links", {"amount": amount, "currency": "ETB", "ttl_seconds": 7 * 86400,
                                              "memo": "Lunch", "to_phone": number}, p.idem(key))


def test_a_number_shows_its_owner_before_you_pay(sms) -> None:
    abebe = _abebe()
    SoftPhone("0922334455", "device-bbbb-2").signup("sara", name="Sara Bekele")
    r = abebe.post("/v1/directory/phone", {"phone": "0922 33 44 55"}).json()
    assert r["found"] and r["person"]["display_name"] == "Sara Bekele" and r["person"]["handle"] == "sara"
    assert abebe.post("/v1/directory/phone", {"phone": "0933445566"}).json() == {
        "found": False, "phone": "+251933445566", "person": None}
    assert abebe.c.get("/v1/directory/sara").status_code == 401  # strangers can't browse names
    assert abebe.c.post("/v1/directory/phone", {"phone": "0922334455"}, format="json").status_code == 401


def test_looking_up_numbers_is_limited(sms, settings) -> None:
    settings.BILYON = {**settings.BILYON, "PHONE_LOOKUPS_PER_DAY": 3}
    abebe = _abebe()
    codes = [abebe.post("/v1/directory/phone", {"phone": f"093344556{i}"}).status_code for i in range(5)]
    assert codes == [200, 200, 200, 429, 429]


def test_money_waits_for_a_new_number_and_lands_when_they_join(sms) -> None:
    abebe = _abebe()
    r = _send(abebe, "0933445566")
    assert r.status_code == 201, r.text
    assert "url" not in r.json()  # the sender never sees the secret
    assert abebe.balance() == 450_000
    to, text = sms[-1]
    assert to == "+251933445566" and "Abebe Kebede sent you 500.00 birr" in text
    link_id, secret = re.search(r"/([0-9a-f-]{36})#(\S+)", text).groups()

    # Someone else who got hold of the SMS can't take it.
    thief = SoftPhone("0944556677", "device-cccc-3")
    thief.signup("thief")
    stolen = thief.post(f"/v1/links/{link_id}/claim", {"secret": secret})
    assert stolen.status_code == 403 and stolen.json()["error"]["code"] == "LINK_NOT_FOR_YOU"

    hana = SoftPhone("0933445566", "device-dddd-4")
    hana.signup("hana")
    assert hana.balance() == 50_000
    assert abebe.c.get(f"/v1/links/{link_id}").json()["status"] == "claimed"
    assert hana.post(f"/v1/links/{link_id}/claim", {"secret": secret}).status_code == 410  # and only once


def test_it_is_refused_for_people_who_already_have_bilyon(sms) -> None:
    abebe = _abebe()
    SoftPhone("0922334455", "device-bbbb-2").signup("sara")
    assert _send(abebe, "0922334455").json()["error"]["code"] == "ALREADY_REGISTERED"
    assert _send(abebe, "0911223344", key="invite-own").json()["error"]["code"] == "SELF_TRANSFER"
    assert abebe.balance() == 500_000


def test_the_preview_says_who_sent_it(sms) -> None:
    abebe = _abebe()
    r = abebe.confirmed("POST", "/v1/links", {"amount": 1_000, "currency": "ETB", "ttl_seconds": 3600, "memo": "hi"},
                        abebe.idem("plain-link"))
    out = abebe.c.get(f"/v1/links/{r.json()['id']}").json()
    assert out["creator"] == {"handle": "abebe", "display_name": "Abebe Kebede"} and out["status"] == "active"
