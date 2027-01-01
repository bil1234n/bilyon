"""Spending limits and velocity controls for payments to other people.

Checked by the ledger *after* it has row-locked the payer's wallet, so two concurrent payments cannot both
squeeze under a limit, and no extra locks are taken (deadlock-free). Converting your own money (FX exchange),
moving it to your own pocket and receiving money are not limited.

Limits are per user in the home currency (birr), over rolling windows. Payments in any currency are converted at the
mid-market rate and added together, so spreading money over several wallets doesn't multiply anyone's limit.
  RISK_MAX_SINGLE_MINOR        largest single payment
  RISK_DAILY_LIMIT_MINOR       total paid out in the last 24 hours
  RISK_HOURLY_MAX_PAYMENTS     number of payments in the last hour (velocity)
  KYC_LIMITS                   lower single / daily caps for KYC level 0 and 1 (level 2 = platform ceilings)

Cooling off: for POST_RESET_COOLDOWN_SECONDS after a PIN reset by SMS, single payments and the *total* paid out are
capped (POST_RESET_MAX_SINGLE_MINOR / _TOTAL_MINOR) and money can't be turned into something untraceable at all: no
offline loads, cash-out codes, payment links or bank payouts. That is what makes a stolen SIM not worth stealing.

Fraud rules (a small, explainable rules engine; each hit is a RiskCase in the ops console):
  frozen        account frozen by operations                          -> refuse (ACCOUNT_FROZEN)
  velocity      >= RISK_VELOCITY_MAX_10MIN payments in 10 minutes      -> BLOCK  (score 90)
  new_payee     first ever payment to this person >= NEW_PAYEE_FLAG    -> FLAG   (score 60)
  after_lockout large payment within an hour of a PIN lockout           -> FLAG   (score 70)
BLOCK refuses the payment (RISK_BLOCKED) and the case is written after the rollback; FLAG lets it through and the
case commits together with the payment.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db.models import Count, Sum
from django.utils import timezone

from apps.core.errors import BilyonError
from apps.fx.home import from_home, to_home

LIMITED_KINDS = {
    "P2P", "FX_TRANSFER", "GESTURE_FLICK", "GESTURE_GRAB", "LINK_ESCROW", "MINIAPP_PAYMENT", "SPLIT_PAYMENT",
    "REQUEST_PAYMENT", "MERCHANT_PAYMENT", "BILL_PAYMENT", "CASHOUT_HOLD", "OFFLINE_RESERVE", "GUEST_PAYMENT",
    "PAYMENT_HOLD", "BANK_TRANSFER",
}
# Ways to turn a balance into cash or something that leaves no trail: closed while cooling off.
IRREVERSIBLE_KINDS = {"OFFLINE_RESERVE", "CASHOUT_HOLD", "LINK_ESCROW", "MERCHANT_PAYOUT", "BANK_TRANSFER"}


class LimitExceeded(BilyonError):
    status_code, code = 422, "LIMIT_EXCEEDED"


class RiskBlocked(BilyonError):
    """Refused by a fraud rule. `case` is recorded by the API error handler once the transaction rolled back."""

    status_code, code = 403, "RISK_BLOCKED"

    def __init__(self, message: str, case: dict[str, Any]) -> None:
        super().__init__(message, detail={"rule": case["rule"]})
        self.case = case


def record_block(exc: RiskBlocked) -> None:
    from apps.compliance.models import RiskCase

    RiskCase.objects.create(**exc.case)


def cooling_off_until(user_id: uuid.UUID) -> Any:
    from apps.accounts.models import User

    reset_at = User.objects.filter(id=user_id).values_list("pin_reset_at", flat=True).first()
    if reset_at is None:
        return None
    until = reset_at + timedelta(seconds=settings.BILYON["POST_RESET_COOLDOWN_SECONDS"])
    return until if until > timezone.now() else None


def _cfg(user_id: uuid.UUID | None = None) -> dict[str, Any]:
    from apps.accounts.models import User

    b = settings.BILYON
    level = (User.objects.filter(id=user_id).values_list("kyc_level", flat=True).first() or 0) if user_id else 2
    single, daily = int(b["RISK_MAX_SINGLE_MINOR"]), int(b["RISK_DAILY_LIMIT_MINOR"])
    if level in b.get("KYC_LIMITS", {}):
        ks, kd = b["KYC_LIMITS"][level]
        single, daily = min(single, ks), min(daily, kd)
    cfg: dict[str, Any] = {"single": single, "daily": daily, "kyc_level": level,
                           "hourly": int(b["RISK_HOURLY_MAX_PAYMENTS"]), "cooling_off_until": None}
    until = cooling_off_until(user_id) if user_id else None
    if until is not None:
        cfg["single"] = min(cfg["single"], int(b["POST_RESET_MAX_SINGLE_MINOR"]))
        cfg["daily"] = min(cfg["daily"], int(b["POST_RESET_MAX_TOTAL_MINOR"]))
        cfg["cooling_off_until"] = until
    return cfg


def usage(user_id: uuid.UUID) -> dict[str, int]:
    """What left this person's wallets, in the home currency."""
    from apps.ledger.models import AccountKind, Posting

    now = timezone.now()
    base = Posting.objects.filter(account__owner_id=user_id, account__kind=AccountKind.USER_WALLET,
                                  amount__lt=0, entry__kind__in=LIMITED_KINDS)
    rows = (base.filter(entry__created_at__gte=now - timedelta(hours=24)).values("currency")
            .annotate(total=Sum("amount")))
    hour = base.filter(entry__created_at__gte=now - timedelta(hours=1)).aggregate(n=Count("entry", distinct=True))["n"]
    return {"daily_used": sum(to_home(-int(r["total"]), r["currency"]) for r in rows), "hourly_count": int(hour)}


def _rules(user_id: uuid.UUID, currency: str, amount: int, payee_id: uuid.UUID | None) -> None:
    from apps.accounts.models import User
    from apps.compliance.models import RiskCase
    from apps.ledger.models import AccountKind, Posting

    b, now, value = settings.BILYON, timezone.now(), to_home(amount, currency)
    u = User.objects.filter(id=user_id).values("frozen_at", "frozen_reason", "pin_locked_until").first() or {}
    if u.get("frozen_at"):
        raise BilyonError("Your account is on hold. Please contact Bilyon support.", code="ACCOUNT_FROZEN",
                          status_code=403)
    case = {"user_id": user_id, "amount": amount, "currency": currency}
    recent = (Posting.objects.filter(account__owner_id=user_id, account__kind=AccountKind.USER_WALLET, amount__lt=0,
                                     entry__kind__in=LIMITED_KINDS, entry__created_at__gte=now - timedelta(minutes=10))
              .values("entry").distinct().count())
    if recent + 1 > b["RISK_VELOCITY_MAX_10MIN"]:
        raise RiskBlocked("This looks unusual, so we paused it. Try again later or contact support.",
                          {**case, "rule": "velocity", "decision": "BLOCK", "score": 90,
                           "detail": {"payments_10min": recent}})
    flags = []
    if payee_id and value >= b["RISK_NEW_PAYEE_FLAG_MINOR"]:
        paid_before = Posting.objects.filter(account__owner_id=payee_id, amount__gt=0,
                                             entry__postings__account__owner_id=user_id,
                                             entry__postings__amount__lt=0).exists()
        if not paid_before:
            flags.append(("new_payee", 60, {"payee_id": str(payee_id)}))
    locked = u.get("pin_locked_until")
    if locked and locked > now - timedelta(hours=1) and value >= b["RISK_NEW_PAYEE_FLAG_MINOR"] // 3:
        flags.append(("after_lockout", 70, {"pin_locked_until": locked.isoformat()}))
    for rule, score, detail in flags:
        RiskCase.objects.create(**case, rule=rule, decision="FLAG", score=score, detail=detail)


def check_outgoing(user_id: uuid.UUID, currency: str, amount: int, payee_id: uuid.UUID | None = None,
                   kind: str = "") -> None:
    """Raise LimitExceeded / RiskBlocked if paying `amount` now would break a limit or a fraud rule. Call with
    the payer's wallet locked. Limits in the error are given in the currency being paid."""
    _rules(user_id, currency, amount, payee_id)
    cfg, used, value = _cfg(user_id), usage(user_id), to_home(amount, currency)
    cooling = cfg["cooling_off_until"]
    paused = "Your PIN was reset recently, so for your safety this is paused until tomorrow"
    if cooling is not None and kind in IRREVERSIBLE_KINDS:
        raise LimitExceeded(paused, code="COOLING_OFF", detail={"limit": "cooling_off", "max": 0, "currency": currency,
                                                                "until": cooling.isoformat()})
    if value > cfg["single"]:
        top = from_home(cfg["single"], currency)
        if cooling is not None:
            raise LimitExceeded("Your PIN was reset recently, so large payments are paused for a while",
                                code="COOLING_OFF", detail={"limit": "cooling_off", "max": top, "currency": currency,
                                                           "until": cooling.isoformat()})
        raise LimitExceeded("Payment exceeds the single-payment limit",
                            detail={"limit": "single", "max": top, "currency": currency,
                                    "kyc_level": cfg["kyc_level"], "can_upgrade": cfg["kyc_level"] < 2})
    if used["daily_used"] + value > cfg["daily"]:
        raise LimitExceeded(
            "Payment exceeds your 24-hour limit" if cooling is None else
            "Your PIN was reset recently, so payments are limited until tomorrow",
            code="LIMIT_EXCEEDED" if cooling is None else "COOLING_OFF", detail={
                "limit": "daily", "max": from_home(cfg["daily"], currency),
                "used": from_home(used["daily_used"], currency), "currency": currency,
                "remaining": from_home(max(0, cfg["daily"] - used["daily_used"]), currency),
                "kyc_level": cfg["kyc_level"], "can_upgrade": cooling is None and cfg["kyc_level"] < 2,
                **({"until": cooling.isoformat()} if cooling else {})})
    if used["hourly_count"] + 1 > cfg["hourly"]:
        raise LimitExceeded("Too many payments in the last hour; try again later",
                            detail={"limit": "hourly", "max": cfg["hourly"]})


def summary(user_id: uuid.UUID, currency: str) -> dict[str, Any]:
    cfg, used = _cfg(user_id), usage(user_id)
    until = cfg["cooling_off_until"]
    left = max(0, cfg["daily"] - used["daily_used"])
    return {"currency": currency, "single_max": from_home(cfg["single"], currency), "kyc_level": cfg["kyc_level"],
            "cooling_off_until": until.isoformat() if until else None, "daily_limit": from_home(cfg["daily"], currency),
            "daily_used": from_home(used["daily_used"], currency), "daily_remaining": from_home(left, currency),
            "hourly_count": used["hourly_count"], "hourly_max": cfg["hourly"]}
