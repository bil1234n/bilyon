"""KYC tiers, fraud rules, freezing, maker-checker adjustments, append-only audit log, ops console."""

from __future__ import annotations

import base64
from datetime import date
from typing import Any

import pytest
from django.db import connection
from django.test import Client

from apps.accounts.models import OtpChallenge, User
from apps.compliance import services
from apps.compliance.models import Adjustment, AuditLog, BusinessCheck, KycSubmission, RiskCase
from tests.conftest import Api, TestUser, balance, fund, step_up

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()


def staff(handle: str, phone: str) -> User:
    from apps.accounts.phone import set_pin

    u = User.objects.create_user(handle, handle.title(), phone=phone, is_staff=True)
    set_pin(u, "604918")
    u.save()
    return u


def send(client: Api, u: TestUser, to: str, amount: int, key: str, ccy: str = "ETB"):  # type: ignore[no-untyped-def]
    body = {"to_handle": to, "amount": amount, "currency": ccy}
    r = client.post("/v1/transfers", body, headers=u.idem(key))
    if r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED":
        tok = step_up(client, u, r.json()["error"]["detail"]["intent"])
        r = client.post("/v1/transfers", body, headers={**u.idem(key), "X-Step-Up-Token": tok})
    return r


def test_kyc_levels_raise_limits_after_review(client: Api, alice: TestUser, bob: TestUser) -> None:
    st = client.get("/v1/me/kyc", headers=alice.h).json()
    assert st["level"] == 0 and st["limits"]["single"] == 500_000 and len(st["levels"]) == 3
    fund(client, alice, "ETB", 3_000_000)
    r = send(client, alice, "bob", 600_000, "kyc-big-1")
    assert r.status_code == 422 and r.json()["error"]["detail"]["can_upgrade"] is True
    bad = client.post(
        "/v1/me/kyc",
        {
            "level": 1,
            "full_name": "Alice W",
            "date_of_birth": "2015-01-01",
            "id_type": "fayda",
            "id_number": "123412341234",
        },
        headers=alice.h,
    )
    assert bad.json()["error"]["code"] == "KYC_AGE"
    bad = client.post(
        "/v1/me/kyc",
        {"level": 1, "full_name": "Alice W", "date_of_birth": "1990-05-01", "id_type": "fayda", "id_number": "1234"},
        headers=alice.h,
    )
    assert bad.json()["error"]["code"] == "KYC_ID_INVALID"
    ok = client.post(
        "/v1/me/kyc",
        {
            "level": 1,
            "full_name": "Alice W",
            "date_of_birth": "1990-05-01",
            "id_type": "fayda",
            "id_number": "1234 1234 1234",
        },
        headers=alice.h,
    )
    assert ok.status_code == 201 and ok.json()["pending"]["level"] == 1
    assert (
        client.post(
            "/v1/me/kyc",
            {
                "level": 1,
                "full_name": "A",
                "date_of_birth": "1990-05-01",
                "id_type": "fayda",
                "id_number": "123412341234",
            },
            headers=alice.h,
        ).json()["error"]["code"]
        == "KYC_PENDING"
    )
    reviewer = staff("ops1", "+251911990001")
    sub = KycSubmission.objects.get()
    with pytest.raises(Exception):  # noqa: B017 - reject needs a reason
        services.review_kyc(reviewer, sub.id, approve=False)
    services.review_kyc(reviewer, sub.id, approve=True)
    assert User.objects.get(id=alice.id).kyc_level == 1
    assert send(client, alice, "bob", 600_000, "kyc-big-2").status_code == 201
    # Level 2 needs an address and a real image
    r = client.post(
        "/v1/me/kyc",
        {
            "level": 2,
            "full_name": "Alice W",
            "date_of_birth": "1990-05-01",
            "id_type": "passport",
            "id_number": "EP1234567",
            "address": "Bole, Addis Ababa",
            "document_base64": base64.b64encode(b"not an image").decode(),
        },
        headers=alice.h,
    )
    assert r.json()["error"]["code"] == "KYC_DOCUMENT_INVALID"
    r = client.post(
        "/v1/me/kyc",
        {
            "level": 2,
            "full_name": "Alice W",
            "date_of_birth": "1990-05-01",
            "id_type": "passport",
            "id_number": "EP1234567",
            "address": "Bole, Addis Ababa",
            "document_base64": PNG,
        },
        headers=alice.h,
    )
    assert r.status_code == 201
    assert AuditLog.objects.filter(action="kyc.approve", actor=reviewer).count() == 1


def test_velocity_rule_blocks_and_records_case_after_rollback(
    client: Api, alice: TestUser, bob: TestUser, settings: Any
) -> None:
    settings.BILYON = {**settings.BILYON, "RISK_VELOCITY_MAX_10MIN": 3}
    fund(client, alice, "ETB", 100_000)
    for i in range(3):
        assert send(client, alice, "bob", 100, f"velocity-{i:04d}").status_code == 201
    r = send(client, alice, "bob", 100, "velocity-0003x")
    assert r.status_code == 403 and r.json()["error"]["code"] == "RISK_BLOCKED"
    case = RiskCase.objects.get(rule="velocity")
    assert case.decision == "BLOCK" and case.score == 90 and str(case.user_id) == alice.id
    assert balance(client, alice, "ETB") == 100_000 - 300  # blocked payment moved nothing


def test_new_payee_large_payment_is_flagged_not_blocked(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, alice, "ETB", 1_000_000)
    assert send(client, alice, "bob", 400_000, "newpayee-0001").status_code == 201
    assert RiskCase.objects.filter(rule="new_payee", decision="FLAG").count() == 1
    assert send(client, alice, "bob", 400_000, "newpayee-0002").status_code == 201  # known payee now
    assert RiskCase.objects.filter(rule="new_payee").count() == 1


def test_frozen_account_cannot_send_but_can_receive(client: Api, alice: TestUser, bob: TestUser) -> None:
    officer = staff("ops2", "+251911990002")
    fund(client, alice, "ETB", 10_000)
    fund(client, bob, "ETB", 10_000)
    services.set_frozen(officer, alice.id, True, "Suspected account takeover")
    me = client.get("/v1/me", headers=alice.h).json()["user"]
    assert me["frozen"] is True
    r = send(client, alice, "bob", 100, "frozen-1")
    assert r.status_code == 403 and r.json()["error"]["code"] == "ACCOUNT_FROZEN"
    assert send(client, bob, "alice", 100, "frozen-2").status_code == 201
    services.set_frozen(officer, alice.id, False, "")
    assert send(client, alice, "bob", 100, "frozen-3").status_code == 201
    assert list(AuditLog.objects.values_list("action", flat=True).order_by("id")) == ["user.freeze", "user.unfreeze"]


def test_adjustments_need_a_second_staff_member(client: Api, alice: TestUser) -> None:
    maker, checker = staff("maker", "+251911990003"), staff("checker", "+251911990004")
    with pytest.raises(Exception):  # noqa: B017 - a vague reason is refused
        services.request_adjustment(maker, alice.id, "ETB", 5_000, "oops")
    adj = services.request_adjustment(maker, alice.id, "ETB", 5_000, "Ticket #4411 duplicate charge refund")
    with pytest.raises(Exception) as e:  # noqa: B017
        services.decide_adjustment(maker, adj.id, approve=True)
    assert "MAKER_CHECKER" in str(getattr(e.value, "code", e.value))
    services.decide_adjustment(checker, adj.id, approve=True)
    assert balance(client, alice, "ETB") == 5_000
    debit = services.request_adjustment(checker, alice.id, "ETB", -2_000, "Ticket #4412 reversal of test credit")
    services.decide_adjustment(maker, debit.id, approve=True)
    assert balance(client, alice, "ETB") == 3_000
    assert Adjustment.objects.filter(status="APPROVED").count() == 2


def test_audit_log_is_append_only(alice: TestUser) -> None:
    officer = staff("ops3", "+251911990005")
    services.audit(officer, "test.action", "user", alice.id)
    with pytest.raises(Exception), connection.cursor() as cur:  # noqa: B017
        cur.execute("UPDATE audit_log SET action = 'tampered'")
    with pytest.raises(Exception), connection.cursor() as cur:  # noqa: B017
        cur.execute("DELETE FROM audit_log")


def _shop(client: Api, u: TestUser, name: str = "Abeba Bakery") -> str:
    client.post("/v1/merchants", {"name": name, "category": "food"}, headers=u.h)
    return client.get("/v1/businesses", headers=u.h).json()["items"][0]["id"]


LICENCE = {"legal_name": "Abeba Tesfaye PLC", "tax_id": "0012 345 678", "licence_number": "aa/bo/03/14/ 6677/2016",
           "document_base64": PNG}


def test_a_shop_gets_its_tick_only_after_staff_saw_the_licence(client: Api, alice: TestUser, bob: TestUser) -> None:
    shop, officer = _shop(client, alice), staff("ops8", "+251911990011")
    path = f"/v1/businesses/{shop}/check"
    assert client.post(path, LICENCE, headers=alice.h).json()["error"]["code"] == "KYC_FIRST"
    User.objects.filter(id=alice.id).update(kyc_level=1)
    for bad, code in [({"tax_id": "123"}, "TAX_ID_INVALID"), ({"licence_number": "<script>"}, "LICENCE_INVALID"),
                      ({"document_base64": base64.b64encode(b"%PDF-1.7").decode()}, "LICENCE_PHOTO_INVALID")]:
        assert client.post(path, {**LICENCE, **bad}, headers=alice.h).json()["error"]["code"] == code
    assert client.post(path, LICENCE, headers=bob.h).status_code == 404  # somebody else's shop
    r = client.post(path, LICENCE, headers=alice.h)
    assert r.status_code == 201 and r.json()["status"] == "pending" and r.json()["tax_id"] == "0012345678"
    assert client.post(path, LICENCE, headers=alice.h).json()["error"]["code"] == "BUSINESS_CHECK_PENDING"
    c = BusinessCheck.objects.get()
    assert base64.b64decode(PNG) not in bytes(c.licence_image)  # sealed in the database
    assert c.licence_plain == base64.b64decode(PNG) and c.licence_number == "AA/BO/03/14/6677/2016"

    services.review_business(officer, c.id, False, "The photo is blurred")
    assert client.get(path, headers=alice.h).json()["reason"] == "The photo is blurred"
    assert client.post(path, LICENCE, headers=alice.h).status_code == 201  # try again
    services.review_business(officer, BusinessCheck.objects.get(status="PENDING").id, True)
    assert client.get("/v1/businesses", headers=alice.h).json()["items"][0]["verified"] is True
    titles = [n["title"] for n in client.get("/v1/notifications", headers=alice.h).json()["items"]]
    assert "Abeba Bakery is checked" in titles
    assert AuditLog.objects.filter(actor=officer, action="business.approve").exists()


def test_the_same_tax_number_behind_two_shops_is_flagged(client: Api, alice: TestUser, bob: TestUser) -> None:
    User.objects.filter(id__in=[alice.id, bob.id]).update(kyc_level=1)
    for u, name in ((alice, "Abeba Bakery"), (bob, "Bole Books")):
        assert client.post(f"/v1/businesses/{_shop(client, u, name)}/check", LICENCE, headers=u.h).status_code == 201
    assert RiskCase.objects.get(rule="shared_tax_id").user_id == User.objects.get(id=bob.id).id


def _ops_login(c: Client, phone: str) -> None:
    OtpChallenge.objects.all().delete()
    r = c.post("/dashboard/login", {"step": "phone", "phone": phone})
    c.post("/dashboard/login?next=/ops/", {"step": "code", "code": r.context["dev_code"]})
    c.post("/dashboard/login?next=/ops/", {"step": "pin", "pin": "604918"})


def test_ops_console_is_staff_only_and_every_page_renders(client: Api, alice: TestUser, bob: TestUser) -> None:
    officer = staff("ops4", "+251911990006")
    other = staff("ops5", "+251911990007")
    User.objects.filter(id=other.id).update(is_staff=False)
    c = Client()
    assert c.get("/ops/")["Location"].startswith("/dashboard/login")
    _ops_login(c, "0911990007")
    assert c.get("/ops/").status_code == 403  # signed in, not staff
    c = Client()
    _ops_login(c, "0911990006")
    client.post(
        "/v1/me/kyc",
        {
            "level": 2,
            "full_name": "Alice W",
            "date_of_birth": "1990-05-01",
            "id_type": "passport",
            "id_number": "EP1234567",
            "address": "Bole",
            "document_base64": PNG,
        },
        headers=alice.h,
    )
    for url in [
        "/ops/",
        "/ops/kyc",
        "/ops/kyc?status=APPROVED",
        "/ops/business",
        "/ops/cases",
        "/ops/adjustments",
        "/ops/users",
        "/ops/users?q=alice",
        f"/ops/users/{alice.id}",
        "/ops/merchants",
        "/ops/audit",
    ]:
        assert c.get(url).status_code == 200, url
    assert b"data:image/png;base64" in c.get("/ops/kyc").content
    sub = KycSubmission.objects.get()
    c.post("/ops/kyc", {"id": str(sub.id), "decision": "approve"})
    assert User.objects.get(id=alice.id).kyc_level == 2
    c.post(f"/ops/users/{bob.id}", {"action": "freeze", "reason": "Chargeback ring"})
    assert User.objects.get(id=bob.id).frozen_at is not None
    c.post(
        "/ops/adjustments",
        {
            "action": "request",
            "user": "alice",
            "amount": "10.00",
            "currency": "ETB",
            "direction": "credit",
            "reason": "Goodwill credit ticket 99",
        },
    )
    adj = Adjustment.objects.get()
    c.post("/ops/adjustments", {"id": str(adj.id), "decision": "approve"})
    assert Adjustment.objects.get().status == "PENDING"  # the requester can't approve
    actions = set(AuditLog.objects.filter(actor=officer).values_list("action", flat=True))
    assert {"kyc.approve", "user.freeze", "adjustment.request"} <= actions
    assert date.today()  # keep import used
