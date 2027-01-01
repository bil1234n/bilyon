"""Sharing a sale with other businesses: a marketplace and its sellers, a shop and its courier (Stripe Connect and
Chapa's subaccounts do the same).

A partner is another Bilyon business that agreed to take part, because a refund takes its share back. The split is
part of the sale's own ledger entry, so either everybody gets their part or nobody does.
"""
from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.errors import BilyonError, Conflict, NotFound
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountKind
from apps.ledger.services import Leg
from apps.merchants.models import Merchant, Partner, Payment

Rule = tuple[Partner, "int | None", "int | None"]  # partner, percent in basis points, or a fixed amount


def _part(amount: int, bps: int | None, flat: int | None) -> int:
    return flat if flat is not None else (amount * (bps or 0) + 5000) // 10000


def _balance(m: Merchant, currency: str) -> Account:
    return ledger.get_or_create_account(m.owner_id, AccountKind.MERCHANT_BALANCE, currency)


def rules(m: Merchant, amount: int, most: int, shares: list[dict[str, Any]] | None) -> list[Rule]:
    """Who gets what of a new payment; `most` is what's left of it after the fee. Naming partners replaces the ones
    that share every sale."""
    if shares is None:
        always: list[Rule] = [(pt, pt.percent_bps, pt.flat_amount) for pt in m.partners.filter(
            status=Partner.Status.ACTIVE, every_sale=True).select_related("business").order_by("created_at")]
        return always if sum(_part(amount, b, f) for _, b, f in always) <= most else []
    if len(shares) > 10:
        raise BilyonError("A payment can be shared with at most 10 partners", code="TOO_MANY_SHARES")
    out: list[Rule] = []
    for s in shares:
        pt = m.partners.filter(id=s["partner"], status=Partner.Status.ACTIVE).select_related("business").first()
        if pt is None:
            raise NotFound("That partner doesn't exist or hasn't accepted yet", code="PARTNER_NOT_FOUND")
        if any(r[0].id == pt.id for r in out):
            raise BilyonError("A partner can be named only once per payment", code="DUPLICATE_PARTNER")
        if s.get("amount") is not None:
            out.append((pt, None, int(s["amount"])))
        elif s.get("percent") is not None:
            out.append((pt, round(float(s["percent"]) * 100), None))
        else:
            out.append((pt, pt.percent_bps, pt.flat_amount))
    if sum(_part(amount, b, f) for _, b, f in out) > most:
        raise BilyonError("The shares and the fee add up to more than the payment", code="SHARES_TOO_LARGE",
                          detail={"most": most})
    return out


def share_out(p: Payment, rest: int) -> list[Leg]:
    """The partners' part of a sale. `rest` is what's left after the fee: charging less than was agreed can make fixed
    shares too big, so nobody gets more than what's left."""
    legs = []
    for s in p.shares.select_related("partner__business").order_by("id"):
        s.amount = min(rest, _part(p.amount, s.percent_bps, s.flat_amount))
        if s.amount > 0:
            s.save(update_fields=["amount"])
            rest -= s.amount
            legs.append(Leg(_balance(s.partner.business, p.currency).id, s.amount, p.currency))
    return legs


def take_back(p: Payment, amount: int, goes_to: Account) -> list[Leg]:
    """What pays for a refund: each partner gives back its part, the business the rest. If a partner has already moved
    its money out, the business covers that too."""
    after = p.amount_refunded + amount
    own = _balance(p.merchant, p.currency)
    due = [(s, _balance(s.partner.business, p.currency), s.amount * after // p.amount - s.returned)
           for s in p.shares.filter(amount__gt=0).select_related("partner__business").order_by("id")]
    # locked in the ledger's own order, before we look at what a partner has left
    ids = {own.id, goes_to.id, *(a.id for _, a, _ in due)}
    fresh = {a.id: a for a in Account.objects.select_for_update().filter(id__in=ids).order_by("id")}
    legs, left = [], amount
    for s, acct, want in due:
        take = min(want, left, fresh[acct.id].balance)
        if take > 0:
            s.returned += take
            s.save(update_fields=["returned"])
            legs.append(Leg(acct.id, -take, p.currency))
            left -= take
    if left:
        legs.append(Leg(own.id, -left, p.currency))
    return legs


def undo_take_back(p: Payment, back: dict[Any, int]) -> None:
    """A refund didn't go through: `back` is what each account got returned."""
    for s in p.shares.filter(amount__gt=0).select_related("partner__business"):
        if got := back.get(_balance(s.partner.business, p.currency).id):
            s.returned -= got
            s.save(update_fields=["returned"])


# --- the partners themselves --------------------------------------------------------------------------------------
def out(pt: Partner) -> dict[str, Any]:
    from apps.merchants.services import merchant_public

    return {"id": str(pt.id), "business": merchant_public(pt.business), "from": merchant_public(pt.merchant),
            "percent": pt.percent_bps / 100 if pt.percent_bps is not None else None, "amount": pt.flat_amount,
            "every_sale": pt.every_sale, "status": pt.status.lower(), "created_at": pt.created_at.isoformat()}


def invite(m: Merchant, short_code: str, *, percent: float | None, amount: int | None, every_sale: bool) -> Partner:
    from apps.merchants.services import lookup

    other = lookup(short_code)
    if other.id == m.id:
        raise BilyonError("That's your own till number", code="PARTNER_SELF")
    if (percent is None) == (amount is None):
        raise BilyonError("Give either a percentage or a fixed amount", code="INVALID_SHARE")
    if (percent is not None and not 0.01 <= percent <= 95) or (amount is not None and amount <= 0):
        raise BilyonError("A share is between 0.01% and 95%, or a fixed amount", code="INVALID_SHARE")
    if m.partners.exclude(status=Partner.Status.ENDED).count() >= 100:
        raise BilyonError("You have the most partners we allow (100)", code="PARTNER_LIMIT")
    try:
        with transaction.atomic():
            pt = Partner.objects.create(merchant=m, business=other, every_sale=every_sale, flat_amount=amount,
                                        percent_bps=round(percent * 100) if percent is not None else None)
            publish(other.owner_id, "partner.invited", {
                "partner_id": str(pt.id), "merchant": m.name, "business": other.name, "percent": percent,
                "amount": amount, "currency": "ETB"})
    except IntegrityError as exc:
        raise Conflict(f"{other.name} is already on your list", code="PARTNER_EXISTS") from exc
    return pt


def answer(business: Merchant, partner_id: Any, accept: bool) -> Partner:
    with transaction.atomic():
        pt = Partner.objects.select_for_update(of=("self",)).select_related("merchant", "business").filter(
            id=partner_id, business=business, status=Partner.Status.INVITED).first()
        if pt is None:
            raise NotFound("That invitation is gone", code="PARTNER_NOT_FOUND")
        pt.status, pt.answered_at = (Partner.Status.ACTIVE if accept else Partner.Status.ENDED), timezone.now()
        pt.save(update_fields=["status", "answered_at"])
        publish(pt.merchant.owner_id, "partner.answered", {"partner_id": str(pt.id), "business": business.name,
                                                           "accepted": accept})
    return pt


def end(m: Merchant, partner_id: Any) -> None:
    """Either side can stop. Payments already created keep the share that was agreed."""
    n = (Partner.objects.filter(Q(merchant=m) | Q(business=m), id=partner_id).exclude(status=Partner.Status.ENDED)
         .update(status=Partner.Status.ENDED, answered_at=timezone.now()))
    if not n:
        raise NotFound("Partner not found", code="PARTNER_NOT_FOUND")
