"""Paying many people at once.

1. **Prepare** (dashboard file, or POST /v1/bulk-payouts): every row is looked up. The name in the file is compared with
   the name on the account; we say whether they match and show initials, never the full name, so a list of phone numbers
   can't be turned into a list of people.
2. **Approve**: only the owner, on their own phone, with their fingerprint or PIN. A stolen dashboard session or API key
   can prepare a list but can't move a birr. The approval names the exact total and number of people.
3. **Send**: the whole amount leaves the business balance at once (PAYOUT_TRANSIT), so a list never runs dry half way.
   Bilyon wallets get theirs immediately, banks when they confirm. What can't be paid comes back, fee included.

Money:  approve  MERCHANT_BALANCE -(total + fees) -> PAYOUT_TRANSIT +total, FEE_REVENUE +fees
        wallet   PAYOUT_TRANSIT -amount -> USER_WALLET +amount        bank  PAYOUT_TRANSIT -amount -> FUNDING +amount
        failed   PAYOUT_TRANSIT -amount, FEE_REVENUE -fee -> MERCHANT_BALANCE +(amount + fee)
"""
from __future__ import annotations

import csv
import io
import re
import secrets
import unicodedata
import uuid
from datetime import timedelta
from difflib import SequenceMatcher
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.phone import normalize_phone
from apps.core.background import later
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound
from apps.core.throttle import hit
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import AccountKind
from apps.ledger.services import Leg
from apps.merchants import webhooks
from apps.merchants.models import Merchant
from apps.risk.services import cooling_off_until
from apps.settlements import rails
from apps.settlements.models import BulkItem, BulkPayout
from apps.settlements.services import bank as bank_of
from apps.settlements.services import fee as bank_fee
from apps.settlements.services import rail

Batch, Item = BulkPayout.Status, BulkItem.Status


# --- reading a file -----------------------------------------------------------------------------------------------
_HEADERS = {"name": "name", "full name": "name", "employee": "name", "phone": "account", "phone number": "account",
            "account": "account", "account number": "account", "phone or account": "account", "bank": "bank",
            "amount": "amount", "salary": "amount", "net pay": "amount", "birr": "amount", "note": "note",
            "reference": "note", "description": "note"}


def read_csv(raw: bytes) -> list[dict[str, Any]]:
    """name, phone or account, bank, amount, note. Columns in any order if the first row names them."""
    if len(raw) > 512 * 1024:
        raise BilyonError("The file is too big (512 KB at most)", code="FILE_TOO_BIG")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BilyonError("Save the file as CSV (UTF-8) and try again", code="FILE_NOT_CSV") from exc
    first = text.split("\n", 1)[0]
    sep = max(",;\t", key=first.count)
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=sep) if any(c.strip() for c in r)]
    if not rows:
        raise BilyonError("The file is empty", code="FILE_EMPTY")
    names = [_HEADERS.get(c.lower().strip()) for c in rows[0]]
    if "amount" in names and "account" in names:
        order, rows = names, rows[1:]
    else:
        order = ["name", "account", "bank", "amount", "note"]
    out = []
    for r in rows:
        d = {k: v for k, v in zip(order, r, strict=False) if k}
        out.append({"name": d.get("name", ""), "account": d.get("account", ""), "bank": d.get("bank", ""),
                    "amount": d.get("amount", ""), "note": d.get("note", "")})
    return out


def _amount(v: Any) -> int:
    if isinstance(v, int) and not isinstance(v, bool):
        return v  # the API talks in santim
    s = re.sub(r"(?i)\s|br\.?|birr|etb|,", "", str(v or ""))
    if not re.fullmatch(r"\d{1,9}(\.\d{1,2})?", s):
        return 0
    whole, _, cents = s.partition(".")
    return int(whole) * 100 + int(cents.ljust(2, "0") or 0)


def _bank_code(v: str) -> str:
    v = re.sub(r"[^a-z]", "", (v or "").lower())
    if v in ("", "bilyon", "wallet", "bilyonwallet"):
        return "bilyon"
    for b in rails.BANKS.values():
        if v in (b.code, re.sub(r"[^a-z]", "", b.name.lower())):
            return b.code
    return v[:16] or "bilyon"


# --- comparing names ----------------------------------------------------------------------------------------------
def _words(name: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower() or name.lower()
    return [w for w in re.split(r"[^\w]+", plain) if len(w) > 1 and w not in ("ato", "wro", "weyzero", "mr", "mrs", "ms", "dr")]


def compare(given: str, real: str) -> str:
    """Names are spelled many ways in Latin letters (Tadesse, Tadese), so near is good enough for "same"."""
    a, b = _words(given), _words(real)
    if not a or not b:
        return "different"

    def near(x: str, others: list[str]) -> bool:
        return any(SequenceMatcher(None, x, y).ratio() >= 0.78 for y in others)

    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    hits = sum(near(w, long_) for w in short)
    if hits == len(short) and len(short) >= 2:
        return "same"
    return "close" if hits else "different"


def _initials(name: str) -> str:
    return " ".join(f"{w[0].upper()}." for w in name.split()[:3] if w)


# --- prepare ------------------------------------------------------------------------------------------------------
def create(m: Merchant, actor: User | None, title: str, rows: list[dict[str, Any]], source: str = "dashboard"
           ) -> BulkPayout:
    most = settings.BILYON["BULK_PAYOUT_MAX_ITEMS"]
    if not rows:
        raise BilyonError("There's nobody on the list", code="LIST_EMPTY")
    if len(rows) > most:
        raise BilyonError(f"At most {most} people per list. Split the file in two.", code="LIST_TOO_LONG")
    hit(f"bulk:{m.id}", 4 * most, 86400, "You've prepared a lot of lists today. Try again tomorrow.")
    items, seen = [], set()
    for i, r in enumerate(rows, 1):
        code, amount, reason = _bank_code(str(r.get("bank", ""))), _amount(r.get("amount")), ""
        account = re.sub(r"[\s-]", "", str(r.get("account") or r.get("phone_number") or r.get("account_number") or ""))
        if code == "bilyon":
            try:
                account = normalize_phone(account)
            except BilyonError:
                reason = "That isn't a phone number"
        elif code not in rails.BANKS:
            reason = "We don't know that bank"
        elif not re.fullmatch(rails.BANKS[code].pattern, account):
            reason = f"That isn't a {rails.BANKS[code].name} {rails.BANKS[code].label.lower()}"
        if not amount:
            reason = reason or "The amount is missing or isn't a number"
        if not reason and (code, account) in seen:
            reason = "This account is on the list twice"
        seen.add((code, account))
        items.append(BulkItem(
            position=i, name=str(r.get("name", ""))[:120], bank=code, account=account[:24], amount=amount or 1,
            fee=0 if code == "bilyon" else bank_fee(), note=str(r.get("note", ""))[:80],
            number="BP-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(10)),
            status=Item.PROBLEM if reason else Item.CHECKING, reason=reason))
    with transaction.atomic():
        b = BulkPayout.objects.create(merchant=m, title=(title.strip() or "Payout")[:80], created_by=actor, source=source)
        for it in items:
            it.batch = b
        BulkItem.objects.bulk_create(items)
        transaction.on_commit(lambda: later(check_names, b.id))
    return b


def check_names(batch_id: uuid.UUID) -> None:
    """Look everybody up, then tell the owner the list is waiting for them."""
    for it in BulkItem.objects.filter(batch_id=batch_id, status=Item.CHECKING):
        real, it.reason, it.status = "", "", Item.READY
        if it.bank == "bilyon":
            u = User.objects.filter(phone=it.account, is_active=True).first()
            if u is None:
                it.status, it.reason = Item.PROBLEM, "Nobody has a Bilyon wallet with this number"
            else:
                it.recipient, real = u, u.display_name
        else:
            try:
                real = rail().resolve(rails.BANKS[it.bank], it.account)
            except NotFound as exc:
                it.status, it.reason = Item.PROBLEM, exc.message
            except BilyonError:
                it.reason = "The bank isn't answering, so the name isn't checked"
        if real:
            it.match, it.found = compare(it.name, real), _initials(real)
        it.save()
    with transaction.atomic():
        b = BulkPayout.objects.select_for_update(of=("self",)).select_related("merchant").get(id=batch_id)
        if b.status == Batch.CHECKING:
            b.status = Batch.READY
            b.save(update_fields=["status"])
            t = totals(b)
            publish(b.merchant.owner_id, "bulk_payout.ready", {
                "batch_id": str(b.id), "merchant": b.merchant.name, "title": b.title, "count": t["count"],
                "amount": t["amount"], "currency": b.currency})


def totals(b: BulkPayout) -> dict[str, int]:
    live = b.items.exclude(status=Item.PROBLEM)
    d = live.aggregate(n=Count("id"), v=Sum("amount"), f=Sum("fee"))
    return {"count": d["n"] or 0, "amount": int(d["v"] or 0), "fees": int(d["f"] or 0),
            "problems": b.items.filter(status=Item.PROBLEM).count(),
            "different": live.filter(match="different").count(),
            "paid": b.items.filter(status=Item.PAID).count(), "failed": b.items.filter(status=Item.FAILED).count()}


def get(m: Merchant, batch_id: Any) -> BulkPayout:
    b = BulkPayout.objects.select_related("merchant", "created_by", "approved_by").filter(id=batch_id, merchant=m).first()
    if b is None:
        raise NotFound("That list doesn't exist", code="BULK_PAYOUT_NOT_FOUND")
    return b


def remove_item(m: Merchant, batch_id: Any, item_id: Any) -> None:
    b = get(m, batch_id)
    if b.status not in (Batch.CHECKING, Batch.READY) or not b.items.filter(id=item_id).delete()[0]:
        raise Conflict("That can't be changed any more", code="BULK_PAYOUT_LOCKED")


def cancel(m: Merchant, batch_id: Any) -> BulkPayout:
    n = BulkPayout.objects.filter(merchant=m, id=batch_id, status__in=[Batch.CHECKING, Batch.READY]).update(
        status=Batch.CANCELLED, finished_at=timezone.now())
    if not n:
        raise Conflict("This list was already approved or cancelled", code="BULK_PAYOUT_LOCKED")
    return get(m, batch_id)


# --- approve ------------------------------------------------------------------------------------------------------
def approve(owner: User, batch_id: Any, *, amount: int, count: int, accept_different: bool) -> BulkPayout:
    """`amount` and `count` are what the owner saw and confirmed: if the list changed since, nothing happens."""
    with transaction.atomic():
        b = (BulkPayout.objects.select_for_update(of=("self",)).select_related("merchant")
             .filter(id=batch_id, merchant__owner=owner).first())
        if b is None:
            raise NotFound("That list doesn't exist", code="BULK_PAYOUT_NOT_FOUND")
        if b.status in (Batch.SENDING, Batch.DONE):
            return b
        if b.status != Batch.READY:
            raise Conflict("This list isn't ready to approve", code="BULK_PAYOUT_NOT_READY")
        m, t = b.merchant, totals(b)
        if m.status != Merchant.Status.ACTIVE or owner.frozen_at is not None:
            raise Forbidden("Payouts are paused for this business", code="PAYOUTS_PAUSED")
        if cooling_off_until(owner.id) is not None:
            raise Forbidden("Your PIN was reset recently, so payouts are paused for a day", code="COOLING_OFF")
        if t["problems"]:
            raise Conflict("Remove the rows we can't pay first", code="BULK_PAYOUT_PROBLEMS", detail=t)
        if not t["count"]:
            raise Conflict("There's nobody left on the list", code="LIST_EMPTY")
        if (t["amount"] + t["fees"], t["count"]) != (amount, count):
            raise Conflict("The list changed since you looked. Check it again.", code="BULK_PAYOUT_CHANGED", detail=t)
        if t["different"] and not accept_different:
            raise Conflict("Some names don't match their account", code="NAMES_DIFFERENT", detail=t)
        bal = ledger.get_or_create_account(m.owner_id, AccountKind.MERCHANT_BALANCE, b.currency)
        legs = [Leg(bal.id, -(t["amount"] + t["fees"]), b.currency),
                Leg(ledger.system(AccountKind.PAYOUT_TRANSIT, b.currency).id, t["amount"], b.currency)]
        if t["fees"]:
            legs.append(Leg(ledger.system(AccountKind.FEE_REVENUE, b.currency).id, t["fees"], b.currency))
        b.entry, _ = ledger.post_entry(kind="BULK_PAYOUT", legs=legs, idempotency_key=f"bulk:{b.id}",
                                       description=f"{b.title}: {t['count']} people",
                                       metadata={"merchant": {"name": m.name, "short_code": m.short_code},
                                                 "batch_id": str(b.id), "title": b.title, "count": t["count"]})
        b.status, b.approved_by, b.approved_at = Batch.SENDING, owner, timezone.now()
        b.save(update_fields=["entry", "status", "approved_by", "approved_at"])
        b.items.filter(status=Item.READY).update(status=Item.QUEUED)
        transaction.on_commit(lambda: later(send, b.id))
    return b


# --- send ---------------------------------------------------------------------------------------------------------
def send(batch_id: uuid.UUID) -> None:
    for pk in list(BulkItem.objects.filter(batch_id=batch_id, status=Item.QUEUED).values_list("id", flat=True)):
        _send_one(pk)
    _finish(batch_id)


def _claimed(item_id: int, status: str) -> BulkItem | None:
    return (BulkItem.objects.select_for_update(of=("self",), skip_locked=True)
            .select_related("batch__merchant", "recipient").filter(id=item_id, status=status).first())


def _move(it: BulkItem, legs: list[Leg], kind: str, **meta: Any) -> None:
    m = it.batch.merchant
    ledger.post_entry(kind=kind, legs=legs, idempotency_key=f"bulkitem:{it.id}", description=f"{it.batch.title} {it.number}",
                      metadata={"merchant": {"name": m.name, "short_code": m.short_code}, "number": it.number,
                                "title": it.note or it.batch.title, **meta})


def _send_one(item_id: int) -> None:
    with transaction.atomic():
        it = _claimed(item_id, Item.QUEUED)
        if it is None:
            return
        b, cur = it.batch, it.batch.currency
        transit = ledger.system(AccountKind.PAYOUT_TRANSIT, cur)
        if it.bank != "bilyon":
            try:
                rail().send(bank_of(it.bank), it.account, it.name, it.amount, cur, it.number)
            except rails.RailDeclined as exc:
                _failed(it, exc.message)
                return
            it.status = Item.SENT
            it.save(update_fields=["status", "updated_at"])
            return
        u = it.recipient
        if u is None or not u.is_active or u.frozen_at is not None:
            _failed(it, "This wallet can't receive money right now")
            return
        _move(it, [Leg(transit.id, -it.amount, cur), Leg(ledger.wallet(u.id, cur).id, it.amount, cur)], "BULK_PAYOUT_PAID")
        it.status = Item.PAID
        it.save(update_fields=["status", "updated_at"])
        publish(u.id, "payout.received", {"amount": it.amount, "currency": cur, "merchant": b.merchant.name,
                                          "note": it.note or b.title})


def _failed(it: BulkItem, why: str) -> None:
    """`it` is locked and its money is in transit: give it back to the business, fee included."""
    cur = it.batch.currency
    bal = ledger.get_or_create_account(it.batch.merchant.owner_id, AccountKind.MERCHANT_BALANCE, cur)
    legs = [Leg(ledger.system(AccountKind.PAYOUT_TRANSIT, cur).id, -it.amount, cur), Leg(bal.id, it.amount + it.fee, cur)]
    if it.fee:
        legs.append(Leg(ledger.system(AccountKind.FEE_REVENUE, cur).id, -it.fee, cur))
    _move(it, legs, "BULK_PAYOUT_RETURNED", reason=why)
    it.status, it.reason = Item.FAILED, why[:200]
    it.save(update_fields=["status", "reason", "updated_at"])


def _finish(batch_id: uuid.UUID) -> None:
    with transaction.atomic():
        b = BulkPayout.objects.select_for_update(of=("self",)).select_related("merchant").get(id=batch_id)
        if b.status != Batch.SENDING or b.items.filter(status__in=BulkItem.ON_THE_WAY).exists():
            return
        b.status, b.finished_at = Batch.DONE, timezone.now()
        b.save(update_fields=["status", "finished_at"])
        webhooks.emit(b.merchant, "bulk_payout.completed", out(b))
        t = totals(b)
        publish(b.merchant.owner_id, "bulk_payout.done", {"batch_id": str(b.id), "title": b.title, "paid": t["paid"],
                                                          "failed": t["failed"]})


def sweep(min_age_seconds: int = 30) -> dict[str, int]:
    """Finish what a restart interrupted, and ask the banks about what's still on its way."""
    old = timezone.now() - timedelta(seconds=min_age_seconds)
    n = {"checked": 0, "sent": 0, "settled": 0}
    for bid in BulkPayout.objects.filter(status=Batch.CHECKING, created_at__lte=old).values_list("id", flat=True):
        check_names(bid)
        n["checked"] += 1
    for pk in list(BulkItem.objects.filter(status=Item.QUEUED, updated_at__lte=old).values_list("id", flat=True)[:500]):
        _send_one(pk)
        n["sent"] += 1
    for pk in list(BulkItem.objects.filter(status=Item.SENT, updated_at__lte=old).order_by("updated_at")
                   .values_list("id", flat=True)[:300]):
        with transaction.atomic():
            it = _claimed(pk, Item.SENT)
            if it is None:
                continue
            try:
                st = rail().status(it.number)
            except Exception:  # noqa: BLE001 - a broken connection must not stop the sweep
                st = {"state": "in_transit"}
            it.checks += 1
            it.save(update_fields=["checks", "updated_at"])
            if st["state"] == "paid":
                cur = it.batch.currency
                _move(it, [Leg(ledger.system(AccountKind.PAYOUT_TRANSIT, cur).id, -it.amount, cur),
                           Leg(ledger.system(AccountKind.FUNDING, cur).id, it.amount, cur)], "BULK_PAYOUT_PAID")
                it.status = Item.PAID
                it.save(update_fields=["status", "updated_at"])
                n["settled"] += 1
            elif st["state"] == "returned":
                _failed(it, str(st.get("reason") or "The bank sent it back"))
                n["settled"] += 1
    for bid in BulkPayout.objects.filter(status=Batch.SENDING).values_list("id", flat=True):
        _finish(bid)
    return n


# --- output -------------------------------------------------------------------------------------------------------
def bank_name(code: str) -> str:
    return "Bilyon" if code == "bilyon" else (rails.BANKS[code].name if code in rails.BANKS else code)


def out(b: BulkPayout, items: bool = False) -> dict[str, Any]:
    d: dict[str, Any] = {
        "id": str(b.id), "title": b.title, "status": b.status.lower(), "currency": b.currency, **totals(b),
        "business": b.merchant.name, "created_at": b.created_at.isoformat(),
        "created_by": b.created_by.display_name if b.created_by else None, "source": b.source,
        "approved_at": b.approved_at.isoformat() if b.approved_at else None,
        "finished_at": b.finished_at.isoformat() if b.finished_at else None}
    if items:
        d["items"] = [{"id": i.id, "name": i.name, "bank": i.bank, "bank_name": bank_name(i.bank),
                       "account_last4": i.account[-4:], "amount": i.amount, "fee": i.fee, "note": i.note,
                       "status": i.status.lower(), "match": i.match or None, "found": i.found or None,
                       "reason": i.reason or None} for i in b.items.all()]
    return d


def waiting_for(owner: User) -> int:
    return BulkPayout.objects.filter(merchant__owner=owner, status=Batch.READY).filter(
        Q(items__isnull=False)).distinct().count()
