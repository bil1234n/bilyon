from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.conf import settings

from apps.compliance.models import RiskCase
from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u, b64u_decode
from apps.merchants import services as merchant_svc
from apps.merchants import team
from apps.merchants.models import Merchant, Payment
from apps.offline import services as offline_svc
from apps.offline.models import Device, OfflineAllowance
from tests.conftest import Api, SoftDevice, TestUser, balance, confirmed, fund
from tests.softphone import SoftPhone


def _setup(client: Api, payer: TestUser, cap: int = 10_000) -> tuple[SoftDevice, dict]:
    fund(client, payer, "ETB", 50_000)
    dev = SoftDevice()
    r = confirmed(client, payer, "/v1/devices", dev.fields(payer.id))
    assert r.status_code == 201, r.text
    r = confirmed(client, payer, "/v1/offline/allowances", {
        "device_id": r.json()["id"], "currency": "ETB", "amount": cap})
    assert r.status_code == 201, r.text
    return dev, r.json()


def _bundle(allowance: dict, token: bytes) -> dict[str, str]:
    return {"allowance": allowance["allowance_cose"], "token": b64u(token)}


def _sync(client: Api, user: TestUser, bundles: list[dict]) -> list[dict]:
    r = client.post("/v1/offline/sync", headers=user.h, json={"bundles": bundles})
    assert r.status_code == 200, r.text
    return r.json()["results"]


def test_allowance_is_escrowed_and_verifiable_offline(client: Api, alice: TestUser) -> None:
    dev, a = _setup(client, alice)
    assert balance(client, alice, "ETB") == 40_000
    assert balance(client, alice, "ETB", "OFFLINE_RESERVE") == 10_000
    # A payee with only the published server key can verify the allowance with no network.
    sk = (client.get("/v1/offline/server-key")).json()
    _, payload = cose.verify1(b64u_decode(a["allowance_cose"]), cose.load_public_key(b64u_decode(sk["public_key"])))
    assert payload["cap"] == 10_000 and payload["dpk"] == dev.public_raw


def test_offline_payment_settles_once(client: Api, alice: TestUser, bob: TestUser) -> None:
    dev, a = _setup(client, alice)
    t1 = dev.mint(a["id"], bob.id, 1_500, "ETB")
    t2 = dev.mint(a["id"], bob.id, 2_500, "ETB")
    res = _sync(client, bob, [_bundle(a, t2), _bundle(a, t1)])
    assert [r["status"] for r in res] == ["SETTLED", "SETTLED"]
    assert balance(client, bob, "ETB") == 4_000
    assert balance(client, alice, "ETB", "OFFLINE_RESERVE") == 6_000
    # Payer syncing the same tokens later is an idempotent no-op.
    res = _sync(client, alice, [_bundle(a, t1), _bundle(a, t2)])
    assert [r["status"] for r in res] == ["DUPLICATE", "DUPLICATE"]
    assert balance(client, bob, "ETB") == 4_000


def test_double_spend_same_seq_rejected_audited_and_frozen(client: Api, alice: TestUser,
                                                                 bob: TestUser, carol: TestUser) -> None:
    dev, a = _setup(client, alice)
    to_bob = dev.mint(a["id"], bob.id, 3_000, "ETB", seq=1)
    to_carol = dev.mint(a["id"], carol.id, 3_000, "ETB", seq=1)  # tampered wallet re-uses seq 1
    assert (_sync(client, bob, [_bundle(a, to_bob)]))[0]["status"] == "SETTLED"
    res = (_sync(client, carol, [_bundle(a, to_carol)]))[0]
    assert res == {"token_hash": res["token_hash"], "status": "REJECTED", "reason": "DOUBLE_SPEND"}
    assert balance(client, carol, "ETB") == 0
    devices = (client.get("/v1/devices", headers=alice.h)).json()["items"]
    assert devices[0]["status"] == "FROZEN"
    audit = (client.get("/v1/offline/audit", headers=alice.h)).json()["items"]
    assert audit[0]["event"] == "DOUBLE_SPEND" and audit[0]["detail"]["seq"] == 1
    case = RiskCase.objects.get(user_id=alice.id)  # and Bilyon's staff hear about it
    assert (case.rule, case.decision) == ("offline_double_spend", "BLOCK") and "twice" in case.title
    # Frozen devices cannot obtain new allowances...
    r = confirmed(client, alice, "/v1/offline/allowances", {
        "device_id": devices[0]["id"], "currency": "ETB", "amount": 100})
    assert r.status_code == 403
    # ...but honest, previously-minted tokens still settle within the escrowed cap.
    honest = dev.mint(a["id"], carol.id, 1_000, "ETB", seq=2)
    assert (_sync(client, carol, [_bundle(a, honest)]))[0]["status"] == "SETTLED"


def test_cap_exceeded_bounded_loss(client: Api, alice: TestUser, bob: TestUser,
                                         carol: TestUser) -> None:
    dev, a = _setup(client, alice, cap=5_000)
    t1 = dev.mint(a["id"], bob.id, 4_000, "ETB")
    t2 = dev.mint(a["id"], carol.id, 4_000, "ETB")  # device signed more than its allowance
    assert (_sync(client, bob, [_bundle(a, t1)]))[0]["status"] == "SETTLED"
    assert (_sync(client, carol, [_bundle(a, t2)]))[0]["reason"] == "CAP_EXCEEDED"
    assert balance(client, alice, "ETB", "OFFLINE_RESERVE") == 1_000
    assert balance(client, alice, "ETB") == 45_000  # platform never goes negative on anyone's behalf


def test_forgeries_rejected(client: Api, alice: TestUser, bob: TestUser) -> None:
    dev, a = _setup(client, alice)
    mallory = SoftDevice()
    forged_token = mallory.mint(a["id"], bob.id, 1_000, "ETB")
    # Allowance re-signed by an attacker key.
    evil = ec.generate_private_key(ec.SECP256R1())
    _, payload = cose.verify1(b64u_decode(a["allowance_cose"]), cose.server_signer().key.public_key())
    forged_allowance = cose.sign1({**payload, "cap": 10**9}, evil, cose.server_signer().kid)
    nonce = offline_svc.new_nonce()
    t_ok = dev.mint(a["id"], bob.id, 100, "ETB", nonce=nonce)
    t_replay_nonce = dev.mint(a["id"], bob.id, 100, "ETB", nonce=nonce)
    t_wrong_ccy = dev.mint(a["id"], bob.id, 100, "EUR")
    t_old = dev.mint(a["id"], bob.id, 100, "ETB", iat=int(time.time()) - 86_400)
    res = _sync(client, bob, [
        _bundle(a, forged_token), {"allowance": b64u(forged_allowance), "token": b64u(t_ok)},
        _bundle(a, t_ok), _bundle(a, t_replay_nonce), _bundle(a, t_wrong_ccy), _bundle(a, t_old),
        {"allowance": a["allowance_cose"], "token": b64u(b"\x00garbage")},
    ])
    reasons = sorted(r.get("reason", r["status"]) for r in res)
    assert reasons == sorted(["BAD_TOKEN_SIGNATURE", "BAD_ALLOWANCE_SIGNATURE", "SETTLED", "NONCE_REPLAY",
                              "CURRENCY_MISMATCH", "OUTSIDE_ALLOWANCE_WINDOW", "BAD_TOKEN_SIGNATURE"])
    assert balance(client, bob, "ETB") == 100


def test_third_party_cannot_sync(client: Api, alice: TestUser, bob: TestUser,
                                       carol: TestUser) -> None:
    dev, a = _setup(client, alice)
    t = dev.mint(a["id"], bob.id, 100, "ETB")
    assert (_sync(client, carol, [_bundle(a, t)]))[0]["reason"] == "NOT_A_PARTY"


def test_release_only_after_sync_grace(client: Api, alice: TestUser, bob: TestUser) -> None:
    dev, a = _setup(client, alice)
    _sync(client, bob, [_bundle(a, dev.mint(a["id"], bob.id, 2_000, "ETB"))])
    r = client.post(f"/v1/offline/allowances/{a['id']}/release", headers=alice.h)
    assert r.status_code == 400 and r.json()["error"]["code"] == "ALLOWANCE_NOT_RELEASABLE"
    past = datetime.now(UTC) - offline_svc.sync_grace() - timedelta(hours=1)
    OfflineAllowance.objects.update(issued_at=past - timedelta(hours=72), expires_at=past)
    assert offline_svc.sweep_releasable() == 1
    assert balance(client, alice, "ETB") == 48_000
    assert balance(client, alice, "ETB", "OFFLINE_RESERVE") == 0
    # Tokens that surface after release are rejected (the reserve is gone).
    late = dev.mint(a["id"], bob.id, 100, "ETB", iat=int(past.timestamp()) - 60)
    assert (_sync(client, bob, [_bundle(a, late)]))[0]["reason"] == "ALLOWANCE_RELEASED"


def test_loading_offline_money_always_needs_confirmation(client: Api, alice: TestUser) -> None:
    """A stolen session must not be able to add its own signing key or move money offline."""
    fund(client, alice, "ETB", 10_000)
    dev = SoftDevice()
    r = client.post("/v1/devices", dev.fields(alice.id), headers=alice.h)
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED"
    assert not Device.objects.exists()
    d = confirmed(client, alice, "/v1/devices", dev.fields(alice.id)).json()
    r = client.post("/v1/offline/allowances", {"device_id": d["id"], "currency": "ETB", "amount": 100},
                    headers=alice.idem())  # even one birr
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED"
    # Registering somebody else's public key fails: you can't prove you hold it.
    other = SoftDevice()
    fake = {**dev.fields(alice.id), "public_key": other.public_b64}
    r = confirmed(client, alice, "/v1/devices", fake)
    assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_KEY_PROOF"


def test_one_step_load_total_cap_and_spending_limit(client: Api, alice: TestUser) -> None:
    fund(client, alice, "ETB", 1_000_000)
    dev = SoftDevice()

    def load(amount: int) -> Any:
        return confirmed(client, alice, "/v1/offline/load", {**dev.fields(alice.id), "amount": amount,
                                                             "currency": "ETB"})

    r = load(200_000)
    assert r.status_code == 201, r.text
    assert r.json()["allowance_cose"] and Device.objects.count() == 1
    assert load(200_001).json()["error"]["code"] == "ALLOWANCE_LIMIT"
    r = load(150_000)
    assert r.json()["error"]["code"] == "ALLOWANCE_TOTAL_LIMIT" and r.json()["error"]["detail"]["remaining"] == 100_000
    assert load(100_000).status_code == 201 and Device.objects.count() == 1
    used = client.get("/v1/me/limits", headers=alice.h, params={"currency": "ETB"}).json()["daily_used"]
    assert used == 300_000  # offline money counts towards the daily limit when it is loaded
    boot = client.get("/v1/offline/bootstrap", headers=alice.h).json()
    assert boot["limits"]["loaded"] == 300_000 and boot["cards"] == []  # no cards for a browser session


def test_allowance_limits_and_bad_keys(client: Api, alice: TestUser) -> None:
    r = confirmed(client, alice, "/v1/devices", {"name": "x", "public_key": b64u(b"\x04" + b"\x01" * 64),
                                                 "proof": b64u(b"\x01" * 64)})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_PUBLIC_KEY"
    fund(client, alice, "ETB", 100)
    dev = SoftDevice()
    d = confirmed(client, alice, "/v1/devices", dev.fields(alice.id, "x")).json()
    r = confirmed(client, alice, "/v1/offline/allowances", {
        "device_id": d["id"], "currency": "ETB", "amount": 10**9})
    assert r.json()["error"]["code"] == "ALLOWANCE_LIMIT"
    r = confirmed(client, alice, "/v1/offline/allowances", {
        "device_id": d["id"], "currency": "ETB", "amount": 500})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INSUFFICIENT_FUNDS"
    assert Device.objects.get(id=uuid.UUID(d["id"])).status == "ACTIVE"


def test_touch_payment_to_a_shop_becomes_a_sale(client: Api, alice: TestUser, bob: TestUser, carol: TestUser) -> None:
    shop = client.post("/v1/merchants", {"name": "Kaldi Coffee", "category": "food"}, headers=bob.h).json()
    mid = shop["merchant"]["id"]
    dev, a = _setup(client, alice)
    # The till was showing an open 120-birr order; the token names it, so that order is marked paid.
    m = Merchant.objects.get(id=mid)
    order = merchant_svc.initialize(m, amount=1_200, currency="ETB", tx_ref="table-4")
    ordered = dev.mint(a["id"], mid, 1_200, "ETB", oid=order.id.bytes)
    plain = dev.mint(a["id"], mid, 1_000, "ETB")
    assert _sync(client, carol, [_bundle(a, plain)])[0]["reason"] == "NOT_A_PARTY"
    team.MerchantMember.objects.create(merchant=m, user_id=carol.id, role="CASHIER")
    res = _sync(client, carol, [_bundle(a, ordered), _bundle(a, plain)])  # the cashier's phone brings them in
    assert [r["status"] for r in res] == ["SETTLED", "SETTLED"], res
    order.refresh_from_db()
    assert order.status == "SUCCEEDED" and str(order.customer_id) == alice.id
    sale = Payment.objects.get(merchant=m, channel="TOUCH")
    assert sale.amount == 1_000 and sale.fee == 15 and sale.status == "SUCCEEDED"
    assert balance(client, bob, "ETB", "MERCHANT_BALANCE") == 2_200 - 18 - 15
    assert balance(client, alice, "ETB", "OFFLINE_RESERVE") == 10_000 - 2_200
    # Paying your own shop is refused, and the payer's own sync afterwards changes nothing.
    assert [r["status"] for r in _sync(client, alice, [_bundle(a, ordered)])] == ["DUPLICATE"]
    bdev, ba = _setup(client, bob)
    assert _sync(client, bob, [_bundle(ba, bdev.mint(ba["id"], mid, 100, "ETB"))])[0]["reason"] == "SELF_PAYMENT"


def test_identity_cards_and_block_list() -> None:
    p = SoftPhone("0911777001")
    p.signup("selamawit", name="Selamawit Bekele")
    p.post("/v1/merchants", {"name": "Selam Bakery", "category": "food"})
    boot = p.get("/v1/offline/bootstrap").json()
    key = cose.load_public_key(b64u_decode(boot["server_key"]["public_key"]))
    cards = [cose.verify1(b64u_decode(c["card"]), key)[1] for c in boot["cards"]]
    assert [(c["knd"], c["nam"], c["ver"]) for c in cards] == [("person", "Selamawit Bekele", False),
                                                              ("business", "Selam Bakery", False)]
    assert all(c["dpk"] == p.device.raw and c["exp"] > time.time() for c in cards)
    assert cose.verify1(b64u_decode(boot["blocked"]), key)[1]["ids"] == b""
    # Once the owner freezes the account, its phones are on the list every other phone carries, and get no new card.
    p.post("/v1/me/freeze")
    p.login()
    boot = p.get("/v1/offline/bootstrap").json()
    ids = cose.verify1(b64u_decode(boot["blocked"]), key)[1]["ids"]
    assert boot["cards"] == [] and bytes.fromhex(cose.kid_for(p.device.raw))[:8] in [ids[i:i + 8] for i in
                                                                                      range(0, len(ids), 8)]


def test_a_modified_phone_cannot_hold_offline_money(client: Api) -> None:
    p = SoftPhone("+251911445566")
    p.signup("rooty")
    key = SoftDevice()
    body = {**key.fields(p.user["id"]), "amount": 10_000, "currency": "ETB"}
    p.post("/v1/sandbox/deposits", {"currency": "ETB", "amount": 50_000}, {"Idempotency-Key": "dep-root-1"})
    assert p.confirmed("POST", "/v1/offline/load", body, {"Idempotency-Key": "load-root-1"}).status_code == 201
    # It was fine when it joined; since then somebody rooted it, and the app says so at the next sign-in.
    p.token = None
    r = p.post("/v1/auth/pin/login", {"phone": p.number, "device_id": p.device_id, "pin": "482915",
                                      "signals": {"rooted": True, "screen_lock": True, "nonsense": 1}})
    p.token = r.json()["session_token"]
    r = p.post("/v1/offline/load", body, {"Idempotency-Key": "load-root-2"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "PHONE_TAMPERED"
    assert p.get("/v1/me").status_code == 200  # everything online still works


# --- changing the key that signs offline money (docs/SECURITY.md) ---------------------------------------------------
def _pem() -> tuple[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return private.decode().replace("\n", "\\n"), public.decode().replace("\n", "\\n")


def test_money_on_phones_survives_a_new_signing_key(client: Api, alice: TestUser, bob: TestUser, monkeypatch: Any) -> None:
    def use(current: str, other: list[str], leaked: list[str]) -> dict:
        monkeypatch.setitem(settings.BILYON, "SERVER_SIGNING_KEY_PEM", current)
        monkeypatch.setitem(settings.BILYON, "SERVER_SIGNING_KEYS_OTHER", other)
        monkeypatch.setitem(settings.BILYON, "SERVER_SIGNING_KEYS_LEAKED", leaked)
        cose.reset_server_signer()
        return client.get("/v1/offline/server-key").json()

    (old, _), (new, new_public) = _pem(), _pem()
    try:
        first = use(old, [new_public], [])  # step 1: announce the next key, its public half is enough
        assert first["others"][0]["kid"] != first["kid"]
        dev, a = _setup(client, alice)
        spend = [dev.mint(a["id"], bob.id, 1_000, "ETB") for _ in range(3)]
        assert _sync(client, bob, [_bundle(a, spend[0])])[0]["status"] == "SETTLED"
        second = use(new, [old], [])  # step 2: switch; the old one still counts
        assert (second["kid"], second["others"][0]["kid"]) == (first["others"][0]["kid"], first["kid"])
        assert _sync(client, bob, [_bundle(a, spend[1])])[0]["status"] == "SETTLED"
        third = use(new, [], [old])  # it leaked: phones aren't told, but money already out there settles
        assert third["others"] == [] and first["kid"] not in str(third)
        assert _sync(client, bob, [_bundle(a, spend[2])])[0]["status"] == "SETTLED"
        thief = SoftDevice()  # whoever holds the leaked key can sign allowances, but not ones we have on record
        forged = cose.ServerSigner(old).sign({**cose.verify1(b64u_decode(a["allowance_cose"]), cose.load_public_key(
            cose.ServerSigner(old).public_raw))[1], "cap": 9_000_000, "dpk": thief.public_raw})
        r = _sync(client, bob, [{"allowance": b64u(forged), "token": b64u(thief.mint(a["id"], bob.id, 500_000, "ETB"))}])
        assert r[0]["reason"] == "ALLOWANCE_MISMATCH"
        use(new, [], [])
        assert _sync(client, bob, [_bundle(a, dev.mint(a["id"], bob.id, 100, "ETB"))])[0]["reason"] == "BAD_ALLOWANCE_SIGNATURE"
    finally:
        monkeypatch.undo()
        cose.reset_server_signer()
