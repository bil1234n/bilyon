"""Agent network: cash in (cash -> e-money) and cash out (e-money -> cash) at agent shops, telebirr / M-PESA style.

Cash in    agent float -amount -> customer wallet +amount; commission AGENT_COMMISSIONS (expense) -> agent wallet.
Cash out   1. customer (PIN):  wallet -(amount+fee) -> WITHDRAWAL_HOLD, gets a one-time 6-digit code (30 min)
           2. agent enters the customer's phone + code:
              WITHDRAWAL_HOLD -(amount+fee) -> agent float +amount, agent wallet +share, FEE_REVENUE +rest
              and hands over the cash. Five wrong codes cancel the voucher; expired vouchers refund automatically.
Codes are stored only as an HMAC; the agent never sees the customer's PIN or balance.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.phone import normalize_phone
from apps.agents.models import Agent, AgentTransaction, Withdrawal
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountKind
from apps.ledger.services import Leg

MAX_CODE_ATTEMPTS = 5
WStatus = Withdrawal.Status


def _cfg(k: str) -> int:
    return int(settings.BILYON[k])


def fee_rules() -> dict[str, int]:
    """The app shows the fee while the amount is typed; the server still works out the one that is charged."""
    return {"bps": _cfg("CASHOUT_FEE_BPS"), "min": _cfg("CASHOUT_FEE_MIN_MINOR"), "max": _cfg("CASHOUT_FEE_MAX_MINOR")}


def cashout_fee(amount: int) -> int:
    f = amount * _cfg("CASHOUT_FEE_BPS") // 10_000
    return max(_cfg("CASHOUT_FEE_MIN_MINOR"), min(_cfg("CASHOUT_FEE_MAX_MINOR"), f))


def _hash(withdrawal_id: Any, code: str) -> str:
    key = (settings.BILYON["SESSION_SECRET"] or settings.SECRET_KEY).encode()
    return hmac.new(key, f"{withdrawal_id}:{code}".encode(), hashlib.sha256).hexdigest()


def agent_of(user: User) -> Agent:
    a = Agent.objects.filter(user=user).first()
    if a is None:
        raise NotFound("This account isn't a Bilyon agent", code="NOT_AN_AGENT")
    if a.status != Agent.Status.ACTIVE:
        raise Forbidden("This agent is suspended. Contact Bilyon.", code="AGENT_SUSPENDED")
    return a


def float_account(a: Agent, currency: str = "ETB") -> Account:
    return ledger.get_or_create_account(a.user_id, AccountKind.AGENT_FLOAT, currency)


# --- operations (staff) -------------------------------------------------------------------------------------------
def create_agent(staff: User, phone: str, name: str, location: str = "") -> Agent:
    from apps.compliance.services import audit, require_staff

    require_staff(staff)
    user = User.objects.filter(phone=normalize_phone(phone)).first()
    if user is None:
        raise NotFound("No Bilyon account uses that number", code="USER_NOT_FOUND")
    if user.kyc_level < 1:
        raise BilyonError("Agents must be ID-verified (KYC level 1 or higher)", code="KYC_REQUIRED")
    if Agent.objects.filter(user=user).exists():
        raise Conflict("Already an agent", code="ALREADY_AGENT")
    while True:
        code = f"{secrets.randbelow(9_000_000) + 1_000_000}"
        if not Agent.objects.filter(code=code).exists():
            break
    a = Agent.objects.create(
        user=user, code=code, name=name.strip()[:80] or user.display_name, location=location[:120], created_by=staff
    )
    float_account(a)
    audit(staff, "agent.create", "agent", a.id, code=code, user=user.handle)
    return a


def set_status(staff: User, agent_id: Any, active: bool) -> Agent:
    from apps.compliance.services import audit, require_staff

    require_staff(staff)
    a = Agent.objects.get(id=agent_id)
    a.status = Agent.Status.ACTIVE if active else Agent.Status.SUSPENDED
    a.save(update_fields=["status"])
    audit(staff, "agent.status", "agent", a.id, status=a.status)
    return a


# --- agent --------------------------------------------------------------------------------------------------------
def topup_float(a: Agent, amount: int, idem: str) -> AgentTransaction:
    """Move e-money from the agent's own wallet into their float (bank top-ups arrive the same way via deposits)."""
    with transaction.atomic():
        entry, created = ledger.transfer(
            source=ledger.wallet(a.user_id, "ETB"),
            destination=float_account(a),
            amount=amount,
            kind="AGENT_FLOAT_TOPUP",
            idempotency_key=f"agent_float:{a.id}:{idem}",
            description="Float top-up",
        )
        if not created:
            return AgentTransaction.objects.get(entry=entry)
        return AgentTransaction.objects.create(agent=a, kind="FLOAT_TOPUP", amount=amount, entry=entry)


def cash_in(a: Agent, phone: str, amount: int, idem: str) -> AgentTransaction:
    if amount < 1_000:
        raise BilyonError("The minimum cash in is 10.00 ETB", code="AMOUNT_TOO_SMALL")
    customer = User.objects.filter(phone=normalize_phone(phone)).first()
    if customer is None:
        raise NotFound("No Bilyon account uses that number", code="USER_NOT_FOUND")
    if customer.id == a.user_id:
        raise BilyonError("Use a float top-up for your own account", code="CASH_IN_SELF")
    commission = amount * _cfg("AGENT_CASHIN_COMMISSION_BPS") // 10_000
    with transaction.atomic():
        legs = [Leg(float_account(a).id, -amount, "ETB"), Leg(ledger.wallet(customer.id, "ETB").id, amount, "ETB")]
        if commission:
            legs += [
                Leg(ledger.system(AccountKind.AGENT_COMMISSIONS, "ETB").id, -commission, "ETB"),
                Leg(ledger.wallet(a.user_id, "ETB").id, commission, "ETB"),
            ]
        entry, created = ledger.post_entry(
            kind="CASH_IN",
            legs=legs,
            idempotency_key=f"cash_in:{a.id}:{idem}",
            description=f"Cash in at {a.name}",
            metadata={"agent": {"name": a.name, "code": a.code}, "customer": customer.handle, "commission": commission},
        )
        if not created:
            return AgentTransaction.objects.get(entry=entry)
        t = AgentTransaction.objects.create(
            agent=a, kind="CASH_IN", customer=customer, amount=amount, commission=commission, entry=entry
        )
        publish(
            customer.id,
            "cashin.completed",
            {"amount": amount, "currency": "ETB", "agent": a.name, "agent_code": a.code},
            notify=True,
        )
    return t


def redeem(a: Agent, phone: str, code: str) -> Withdrawal:
    """Agent side of cash out. Wrong codes count against the voucher (5 strikes cancel it)."""
    customer = User.objects.filter(phone=normalize_phone(phone)).first()
    if customer is None:
        raise NotFound("No Bilyon account uses that number", code="USER_NOT_FOUND")
    code = (code or "").strip()
    now = timezone.now()
    with transaction.atomic():
        w = (
            Withdrawal.objects.select_for_update()
            .filter(customer=customer, status=WStatus.ACTIVE, expires_at__gt=now)
            .order_by("-created_at")
            .first()
        )
        if w is None:
            raise NotFound(
                "No active cash-out for this number. Ask the customer to create one.", code="NO_ACTIVE_WITHDRAWAL"
            )
        if not hmac.compare_digest(w.code_hash, _hash(w.id, code)):
            w.failed_attempts += 1
            locked = w.failed_attempts >= MAX_CODE_ATTEMPTS
            w.save(update_fields=["failed_attempts"])
            if locked:
                _close(w, WStatus.CANCELLED, "Too many wrong codes")
            err = BilyonError(
                "Wrong code. The cash-out was cancelled for safety; the customer got the money back."
                if locked
                else f"Wrong code. {MAX_CODE_ATTEMPTS - w.failed_attempts} tries left.",
                code="WITHDRAWAL_LOCKED" if locked else "WRONG_CODE",
            )
        else:
            err = None
            share = w.fee * _cfg("AGENT_CASHOUT_SHARE_BPS") // 10_000
            legs = [
                Leg(ledger.system(AccountKind.WITHDRAWAL_HOLD, w.currency).id, -(w.amount + w.fee), w.currency),
                Leg(float_account(a, w.currency).id, w.amount, w.currency),
            ]
            if share:
                legs.append(Leg(ledger.wallet(a.user_id, w.currency).id, share, w.currency))
            if w.fee - share:
                legs.append(Leg(ledger.system(AccountKind.FEE_REVENUE, w.currency).id, w.fee - share, w.currency))
            w.close_entry, _ = ledger.post_entry(
                kind="CASH_OUT",
                legs=legs,
                idempotency_key=f"cash_out:{w.id}",
                description=f"Cash out at {a.name}",
                metadata={"agent": {"name": a.name, "code": a.code}, "customer": customer.handle, "fee": w.fee},
            )
            w.status, w.agent, w.closed_at = WStatus.REDEEMED, a, now
            w.save()
            AgentTransaction.objects.create(
                agent=a, kind="CASH_OUT", customer=customer, amount=w.amount, commission=share, entry=w.close_entry
            )
            publish(
                customer.id,
                "cashout.completed",
                {
                    "withdrawal_id": str(w.id),
                    "amount": w.amount,
                    "fee": w.fee,
                    "currency": w.currency,
                    "agent": a.name,
                    "agent_code": a.code,
                },
                notify=True,
            )
    if err:  # raised after COMMIT so the attempt counter / lock persists
        raise err
    return w


# --- customer -----------------------------------------------------------------------------------------------------
def create_withdrawal(customer: User, amount: int, idem: str) -> tuple[Withdrawal, str | None]:
    """Returns (withdrawal, code). The code is only returned the first time; replays return None."""
    if amount < 1_000:
        raise BilyonError("The minimum cash out is 10.00 ETB", code="AMOUNT_TOO_SMALL")
    if amount % 100:
        raise BilyonError("Cash out whole birr amounts", code="AMOUNT_NOT_WHOLE")
    fee = cashout_fee(amount)
    with transaction.atomic():
        if Withdrawal.objects.filter(customer=customer, status=WStatus.ACTIVE, expires_at__gt=timezone.now()).exists():
            prior = Withdrawal.objects.filter(
                customer=customer, hold_entry__idempotency_key=f"cashout:{customer.id}:{idem}"
            ).first()
            if prior:
                return prior, None
            raise Conflict(
                "You already have an active cash-out code. Use or cancel it first.", code="WITHDRAWAL_ACTIVE"
            )
        entry, created = ledger.transfer(
            source=ledger.wallet(customer.id, "ETB"),
            destination=ledger.system(AccountKind.WITHDRAWAL_HOLD, "ETB"),
            amount=amount + fee,
            kind="CASHOUT_HOLD",
            limit_payer=customer.id,
            idempotency_key=f"cashout:{customer.id}:{idem}",
            description="Cash out code",
            metadata={"fee": fee},
        )
        if not created:
            return Withdrawal.objects.get(hold_entry=entry), None
        code = f"{secrets.randbelow(1_000_000):06d}"
        w = Withdrawal(
            customer=customer,
            amount=amount,
            fee=fee,
            hold_entry=entry,
            expires_at=timezone.now() + timedelta(minutes=_cfg("CASHOUT_CODE_TTL_MINUTES")),
        )
        w.code_hash = _hash(w.id, code)
        w.save()
    return w, code


def _close(w: Withdrawal, status: str, reason: str) -> None:
    w.close_entry, _ = ledger.transfer(
        source=ledger.system(AccountKind.WITHDRAWAL_HOLD, w.currency),
        destination=ledger.wallet(w.customer_id, w.currency),
        amount=w.amount + w.fee,
        kind="CASHOUT_RELEASE",
        idempotency_key=f"cashout_release:{w.id}",
        description=f"Cash out {status.lower()}: {reason}",
    )
    w.status, w.closed_at = status, timezone.now()
    w.save()


def cancel_withdrawal(customer: User, withdrawal_id: Any) -> Withdrawal:
    with transaction.atomic():
        w = Withdrawal.objects.select_for_update().filter(id=withdrawal_id, customer=customer).first()
        if w is None:
            raise NotFound("Cash-out not found", code="NOT_FOUND")
        if w.status != WStatus.ACTIVE:
            raise Conflict("This cash-out is already closed", code="WITHDRAWAL_CLOSED")
        _close(w, WStatus.CANCELLED, "cancelled by you")
    return w


def expire_due(now: Any = None) -> int:
    now = now or timezone.now()
    n = 0
    for wid in Withdrawal.objects.filter(status=WStatus.ACTIVE, expires_at__lte=now).values_list("id", flat=True)[:500]:
        with transaction.atomic():
            w = Withdrawal.objects.select_for_update(skip_locked=True).filter(id=wid, status=WStatus.ACTIVE).first()
            if w:
                _close(w, WStatus.EXPIRED, "code expired")
                n += 1
    return n


# --- serializers ----------------------------------------------------------------------------------------------------
def withdrawal_out(w: Withdrawal, code: str | None = None) -> dict[str, Any]:
    return {
        "id": str(w.id),
        "amount": w.amount,
        "fee": w.fee,
        "total": w.amount + w.fee,
        "currency": w.currency,
        "status": w.status.lower(),
        "expires_at": w.expires_at.isoformat(),
        "code": code,
        "agent": {"name": w.agent.name, "code": w.agent.code} if w.agent_id and w.agent else None,
        "created_at": w.created_at.isoformat(),
        "closed_at": w.closed_at.isoformat() if w.closed_at else None,
    }


def agent_out(a: Agent) -> dict[str, Any]:
    day = timezone.now() - timedelta(hours=24)
    today = a.transactions.filter(created_at__gte=day).aggregate(
        cash_in=Sum("amount", filter=Q(kind="CASH_IN")),
        cash_out=Sum("amount", filter=Q(kind="CASH_OUT")),
        commission=Sum("commission"),
        count=Count("id", filter=~Q(kind="FLOAT_TOPUP")),
    )
    return {
        "id": str(a.id),
        "code": a.code,
        "name": a.name,
        "location": a.location,
        "status": a.status.lower(),
        "float": float_account(a).balance,
        "currency": "ETB",
        "today": {k: v or 0 for k, v in today.items()},
        "commission_total": a.transactions.aggregate(v=Sum("commission"))["v"] or 0,
    }


def tx_out(t: AgentTransaction) -> dict[str, Any]:
    return {
        "id": t.id,
        "kind": t.kind.lower(),
        "amount": t.amount,
        "commission": t.commission,
        "currency": t.currency,
        "customer": t.customer.display_name if t.customer_id and t.customer else None,
        "created_at": t.created_at.isoformat(),
    }
