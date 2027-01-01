"""Merchant team roles in the dashboard, the dashboard disputes flow, and the ops dispute/bill/ledger pages."""

# ruff: noqa: F811  (pytest fixtures imported from test_dashboard)
from __future__ import annotations

from typing import Any

from django.test import Client

from apps.accounts.models import User
from apps.accounts.phone import set_pin
from apps.disputes.models import Dispute
from apps.ledger import reconcile
from apps.merchants.models import Merchant, MerchantMember, TeamActivity
from tests.conftest import Api, TestUser, balance, fund
from tests.test_compliance import _ops_login, staff
from tests.test_dashboard import owner, web_login  # noqa: F401 (fixture)
from tests.test_merchants import pay_checkout


def teammate(handle: str, phone: str) -> User:
    u = User.objects.create_user(handle, handle.title(), phone=phone)
    set_pin(u, "638291")
    u.save()
    return u


def test_roles_limit_what_teammates_can_do(owner: dict, client: Api, alice: TestUser) -> None:
    c = Client()
    web_login(c)
    c.post("/dashboard/welcome", {"name": "Tsion Bakery", "category": "food"})
    m = Merchant.objects.get(owner=owner["user"])
    c.post("/dashboard/mode/live")
    sup = teammate("selam", "+251913000001")
    dev = teammate("yonas", "+251913000002")
    r = c.post("/dashboard/team", {"action": "invite", "phone": "0913000001", "role": "SUPPORT"}, follow=True)
    assert b"Teammate added" in r.content
    c.post("/dashboard/team", {"action": "invite", "phone": "0913000002", "role": "VIEWER"})
    assert (
        b"No Bilyon account"
        in c.post("/dashboard/team", {"action": "invite", "phone": "0913000099", "role": "VIEWER"}, follow=True).content
    )
    dev_mm = MerchantMember.objects.get(user=dev)
    c.post("/dashboard/team", {"action": "role", "member": dev_mm.id, "role": "DEVELOPER"})
    assert MerchantMember.objects.get(id=dev_mm.id).role == "DEVELOPER"

    # a live sale to refund
    fund(client, alice, "ETB", 50_000)
    from apps.merchants import services

    p = services.initialize(m, amount=5_000, currency="ETB", title="Cake", livemode=True)
    pay_checkout(client, alice, str(p.id))

    s = Client()
    web_login(s, phone="0913000001")
    home = s.get("/dashboard/")
    assert home.status_code == 200 and b"support</div>" in home.content and b"Developers" not in home.content
    assert s.get("/dashboard/developers")["Location"] == "/dashboard/"  # page needs the developer permission
    assert s.get("/dashboard/payouts")["Location"] == "/dashboard/"
    r = s.post(f"/dashboard/payments/{p.id}", {"action": "refund", "amount": "10.00", "reason": "stale"}, follow=True)
    assert b"Refund sent" in r.content
    assert b"No access" not in s.get("/dashboard/team").content
    assert (
        s.post(
            "/dashboard/team", {"action": "invite", "phone": "0913000002", "role": "ADMIN"}, follow=True
        ).content.count(b"Your role doesn")
        == 1
    )

    d = Client()
    web_login(d, phone="0913000002")
    assert d.get("/dashboard/developers").status_code == 200
    r = d.post(f"/dashboard/payments/{p.id}", {"action": "refund", "amount": "5.00", "reason": "x"}, follow=True)
    assert b"Your role doesn" in r.content
    assert balance(client, alice, "ETB") == 50_000 - 5_000 + 1_000  # only the support refund went through

    act = list(TeamActivity.objects.filter(merchant=m).values_list("summary", "actor__handle"))
    assert ("Refund sent: " + p.ref_id, "selam") in act and any(a[0].startswith("Teammate added") for a in act)
    # leaving the team
    mm = MerchantMember.objects.get(user=sup)
    s.post("/dashboard/team", {"action": "remove", "member": mm.id})
    assert not MerchantMember.objects.filter(user=sup).exists()
    assert s.get("/dashboard/")["Location"] == "/dashboard/welcome"


def test_dashboard_dispute_respond_and_ops_decide(owner: dict, client: Api, alice: TestUser) -> None:
    c = Client()
    web_login(c)
    c.post("/dashboard/welcome", {"name": "Tsion Bakery", "category": "food"})
    c.post("/dashboard/mode/live")
    m = Merchant.objects.get(owner=owner["user"])
    from apps.merchants import services

    fund(client, alice, "ETB", 50_000)
    p = services.initialize(m, amount=20_000, currency="ETB", title="Wedding cake", livemode=True)
    pay_checkout(client, alice, str(p.id))
    d = client.post(
        "/v1/me/disputes",
        {"payment_id": str(p.id), "reason": "not_as_described", "note": "The cake was the wrong flavour entirely"},
        headers=alice.h,
    ).json()
    lst = c.get("/dashboard/disputes")
    assert lst.status_code == 200 and d["number"].encode() in lst.content
    page = c.get(f"/dashboard/disputes/{d['id']}")
    assert page.status_code == 200 and b"wrong flavour" in page.content and b"Send response" in page.content
    r = c.post(
        f"/dashboard/disputes/{d['id']}",
        {"response": "Customer approved the flavour in writing on Friday.", "receipt_reference": "ORD-118"},
        follow=True,
    )
    assert b"Response sent" in r.content and Dispute.objects.get(id=d["id"]).status == "UNDER_REVIEW"

    staff("opsd", "+251911990016")
    o = Client()
    _ops_login(o, "0911990016")
    q = o.get("/ops/disputes")
    assert q.status_code == 200 and b"ORD-118" in q.content
    o.post("/ops/disputes", {"id": d["id"], "outcome": "customer", "note": "Photos show a different cake"})
    assert Dispute.objects.get(id=d["id"]).status == "LOST"
    assert balance(client, alice, "ETB") == 50_000
    for url in ["/ops/disputes?tab=closed", "/ops/disputes?tab=waiting", "/ops/bills", "/ops/ledger"]:
        assert o.get(url).status_code == 200, url
    assert b"All checks passed" in o.get("/ops/ledger").content
    assert reconcile.run()["ok"]


def test_ops_bills_page_reconciles_and_refunds(client: Api, alice: TestUser, settings: Any) -> None:
    from apps.bills import services as bills
    from tests.test_bills_notifications import pay_bill

    fund(client, alice, "ETB", 100_000)

    class Stuck(bills.SandboxAdapter):
        def status(self, *a: Any, **k: Any) -> dict[str, Any]:
            return {"state": "pending"}

    bills.set_adapter(Stuck())
    try:
        pay_bill(
            client, alice, {"biller": "ethio_airtime", "account_number": "0911448888", "amount": 5_000}, "bill-ops-0001"
        )
        settings.BILYON = {**settings.BILYON, "BILLS_PENDING_REVIEW_HOURS": 0}
        staff("opsb", "+251911990017")
        o = Client()
        _ops_login(o, "0911990017")
        assert b"still pending" in o.post("/ops/bills", {"action": "reconcile"}, follow=True).content
        bill = bills.needs_review().first()
        r = o.post("/ops/bills", {"id": bill.id, "reason": "Ethio telecom ticket 5531: not received"}, follow=True)
        assert b"Refunded to the customer" in r.content
        assert balance(client, alice, "ETB") == 100_000
    finally:
        bills.set_adapter(None)


def test_reconcile_detects_tampered_balance(client: Api, alice: TestUser) -> None:
    from django.core.management import call_command

    from apps.ledger.models import Account

    fund(client, alice, "ETB", 10_000)
    assert reconcile.run()["ok"]
    Account.objects.filter(owner_id=alice.id, kind="USER_WALLET", currency="ETB").update(
        balance=10_500
    )  # edited outside the ledger
    r = reconcile.run()
    assert not r["ok"] and len(r["drift"]) == 1 and r["trial"]["ETB"] == 500
    import pytest

    with pytest.raises(SystemExit):
        call_command("bilyon_reconcile")


def test_staff_run_the_till_from_their_own_app(client) -> None:
    """A cashier sees the shop, takes payments for it, and can't do anything their role doesn't allow."""
    from tests.softphone import SoftPhone

    owner = SoftPhone("0911223344")
    owner.signup("kaleb")
    shop = owner.post("/v1/merchants", {"name": "Bole Bakery", "category": "food"}).json()["merchant"]
    cashier = SoftPhone("0922334455", "device-bbbb-2")
    cashier.signup("hiwot")
    m = Merchant.objects.get(id=shop["id"])
    MerchantMember.objects.create(merchant=m, user_id=cashier.user["id"], role="CASHIER")
    biz = cashier.get("/v1/businesses").json()["items"]
    assert [(b["name"], b["role"], "accept" in b["can"], "refund" in b["can"]) for b in biz] == [
        ("Bole Bakery", "cashier", True, False)]
    h = {"Bilyon-Business": shop["id"]}
    r = cashier.request("POST", "/v1/checkout/initialize", {"amount": 5_000, "currency": "ETB", "title": "Bread"}, h)
    assert r.status_code == 201, r.text
    assert cashier.get("/v1/merchants/me", h).json()["merchant"]["name"] == "Bole Bakery"
    refund = cashier.request("POST", "/v1/refunds", {"tx_ref": r.json()["tx_ref"], "amount": 100}, {
        **h, **cashier.idem()})
    assert refund.status_code == 403 and refund.json()["error"]["code"] == "ROLE_FORBIDDEN"
    renamed = cashier.request("PATCH", "/v1/merchants/me", {"name": "Mine now"}, h)
    assert renamed.json()["error"]["code"] == "ROLE_FORBIDDEN"
    # without the header it's their own business, which doesn't exist
    assert cashier.get("/v1/merchants/me").json()["error"]["code"] == "NOT_A_MERCHANT"
    stranger = SoftPhone("0933445566", "device-cccc-3")
    stranger.signup("stranger")
    assert stranger.get("/v1/merchants/me", h).json()["error"]["code"] == "BUSINESS_NOT_FOUND"
