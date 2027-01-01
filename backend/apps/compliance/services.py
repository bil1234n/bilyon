"""KYC, freezing, maker-checker adjustments and the staff audit trail. Every staff action goes through `audit()`."""

from __future__ import annotations

import base64
import binascii
import re
import uuid
from datetime import date
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts import security
from apps.accounts.models import User
from apps.accounts.security import client_ip
from apps.compliance.models import Adjustment, AuditLog, BusinessCheck, KycSubmission, RiskCase
from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import AccountKind
from apps.merchants.models import Merchant

MAX_DOC_BYTES = 2 * 1024 * 1024
LEVEL_NAMES = {0: "Basic", 1: "Verified", 2: "Full"}


def audit(actor: User, action: str, target_type: str, target_id: Any, request: Any = None, **detail: Any) -> None:
    AuditLog.objects.create(
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        detail=detail,
        ip=client_ip(request),
    )


def require_staff(user: Any) -> None:
    if not (user and user.is_authenticated and user.is_staff):
        raise Forbidden("Operations staff only", code="STAFF_ONLY")


# --- KYC ----------------------------------------------------------------------------------------------------------
def limits_for(level: int) -> dict[str, int]:
    b = settings.BILYON
    single, daily = int(b["RISK_MAX_SINGLE_MINOR"]), int(b["RISK_DAILY_LIMIT_MINOR"])
    if level in b["KYC_LIMITS"]:
        ks, kd = b["KYC_LIMITS"][level]
        single, daily = min(single, ks), min(daily, kd)
    return {"single": single, "daily": daily}


def kyc_status(user: User) -> dict[str, Any]:
    pending = user.kyc_submissions.filter(status=KycSubmission.Status.PENDING).order_by("-created_at").first()
    last = user.kyc_submissions.exclude(status=KycSubmission.Status.PENDING).order_by("-created_at").first()
    return {
        "level": user.kyc_level,
        "level_name": LEVEL_NAMES.get(user.kyc_level, "Basic"),
        "limits": limits_for(user.kyc_level),
        "levels": [
            {
                "level": lv,
                "name": LEVEL_NAMES[lv],
                **limits_for(lv),
                "requires": ["Phone number"]
                if lv == 0
                else ["National ID / passport", "Date of birth"]
                if lv == 1
                else ["Photo of your ID", "Home address"],
            }
            for lv in (0, 1, 2)
        ],
        "pending": {"id": str(pending.id), "level": pending.level, "submitted_at": pending.created_at.isoformat()}
        if pending
        else None,
        "last_decision": {
            "status": last.status.lower(),
            "level": last.level,
            "reason": last.rejection_reason or None,
            "at": last.reviewed_at.isoformat() if last.reviewed_at else None,
        }
        if last
        else None,
        "frozen": user.frozen_at is not None,
    }


def _photo(document_base64: str, what: str, code: str = "KYC_DOCUMENT") -> tuple[bytes, str]:
    try:
        doc = base64.b64decode(document_base64, validate=True) if document_base64 else b""
    except (binascii.Error, ValueError) as exc:
        raise BilyonError(f"The photo of your {what} couldn't be read", code=f"{code}_INVALID") from exc
    if not doc or len(doc) > MAX_DOC_BYTES:
        raise BilyonError(f"Add a photo of your {what} (max 2 MB)", code=f"{code}_REQUIRED")
    kind = "image/png" if doc[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg" if doc[:3] == b"\xff\xd8\xff" else ""
    if not kind:
        raise BilyonError(f"The photo of your {what} must be a JPEG or PNG", code=f"{code}_INVALID")
    return doc, kind


def submit_kyc(
    user: User,
    *,
    level: int,
    full_name: str,
    date_of_birth: date,
    id_type: str,
    id_number: str,
    address: str = "",
    document_base64: str = "",
    request: Any = None,
) -> KycSubmission:
    if level not in (1, 2) or level <= user.kyc_level:
        raise BilyonError("Choose a level above your current one", code="KYC_LEVEL_INVALID")
    if user.kyc_submissions.filter(status=KycSubmission.Status.PENDING).exists():
        raise Conflict("You already have a verification under review", code="KYC_PENDING")
    age = (timezone.localdate() - date_of_birth).days // 365
    if age < 18 or age > 120:
        raise BilyonError("You must be 18 or older", code="KYC_AGE")
    id_number = re.sub(r"[\s-]", "", id_number).upper()
    if id_type == KycSubmission.IdType.FAYDA and not re.fullmatch(r"\d{12}", id_number):
        raise BilyonError("A Fayda FIN has 12 digits", code="KYC_ID_INVALID")
    if not re.fullmatch(r"[A-Z0-9]{5,20}", id_number):
        raise BilyonError("Check the ID number", code="KYC_ID_INVALID")
    doc, doc_type = None, ""
    if level == 2:
        if not address.strip():
            raise BilyonError("Your address is required for full verification", code="KYC_ADDRESS_REQUIRED")
        doc, doc_type = _photo(document_base64, "ID")
    sub = KycSubmission(
        user=user,
        level=level,
        full_name=full_name.strip()[:120],
        date_of_birth=date_of_birth,
        id_type=id_type,
        address=address.strip()[:200],
        document_type=doc_type,
    )
    sub.set_document(id_number, doc)
    sub.save()
    twin = KycSubmission.objects.filter(id_hash=sub.id_hash).exclude(user=user).first()
    if twin is not None:  # one document, two people: a mule account or an identity thief
        RiskCase.objects.create(user=user, rule="shared_id", decision="FLAG", score=80, amount=0, currency="ETB",
                                detail={"other_user": str(twin.user_id), "submission": str(sub.id)})
    security.record(user, "PROFILE_UPDATED", request, kyc_submitted=level)
    return sub


def review_kyc(staff: User, sub_id: uuid.UUID, approve: bool, reason: str = "", request: Any = None) -> KycSubmission:
    require_staff(staff)
    with transaction.atomic():
        sub = KycSubmission.objects.select_for_update(of=("self",)).select_related("user").filter(id=sub_id).first()
        if sub is None:
            raise NotFound("Submission not found", code="KYC_NOT_FOUND")
        if sub.status != KycSubmission.Status.PENDING:
            raise Conflict("Already reviewed", code="KYC_ALREADY_REVIEWED")
        if sub.user_id == staff.id:
            raise Forbidden("You can't review your own verification", code="SELF_REVIEW")
        if not approve and not reason.strip():
            raise BilyonError("Give the customer a reason", code="REASON_REQUIRED")
        sub.status = KycSubmission.Status.APPROVED if approve else KycSubmission.Status.REJECTED
        sub.reviewer, sub.reviewed_at, sub.rejection_reason = staff, timezone.now(), reason.strip()[:200]
        sub.save()
        if approve:
            # From now on the public name is the checked one: it carries the "verified" tick when people touch to pay.
            User.objects.filter(id=sub.user_id, kyc_level__lt=sub.level).update(
                kyc_level=sub.level, display_name=sub.full_name[:80])
        audit(
            staff,
            "kyc.approve" if approve else "kyc.reject",
            "user",
            sub.user_id,
            request,
            level=sub.level,
            submission=str(sub.id),
            reason=reason,
        )
        publish(sub.user_id, "kyc.updated", {"status": sub.status.lower(), "level": sub.level, "reason": reason})
    return sub


# --- business checks ----------------------------------------------------------------------------------------------
def business_check_out(m: Merchant) -> dict[str, Any]:
    last = m.checks.order_by("-created_at").first()
    return {"verified": m.verified_at is not None, "name": m.name,
            "status": last.status.lower() if last else None,
            "legal_name": last.legal_name if last else "", "tax_id": last.tax_id if last else "",
            "licence_number": last.licence_number if last else "",
            "reason": last.rejection_reason or None if last else None,
            "submitted_at": last.created_at.isoformat() if last else None}


def submit_business(owner: User, m: Merchant, *, legal_name: str, tax_id: str, licence_number: str,
                    document_base64: str, request: Any = None) -> BusinessCheck:
    if m.owner_id != owner.id:
        raise Forbidden("Only the owner can do this", code="OWNER_ONLY")
    if m.verified_at is not None:
        raise Conflict("Your business is already checked", code="BUSINESS_VERIFIED")
    if owner.kyc_level < 1:
        raise BilyonError("Verify your own ID first: we check the person behind the shop too", code="KYC_FIRST")
    if m.checks.filter(status=BusinessCheck.Status.PENDING).exists():
        raise Conflict("We're already looking at your licence", code="BUSINESS_CHECK_PENDING")
    tax_id = re.sub(r"\D", "", tax_id)
    if len(tax_id) != 10:
        raise BilyonError("A tax number (TIN) has 10 digits", code="TAX_ID_INVALID")
    licence_number = re.sub(r"\s+", "", licence_number).upper()
    if not re.fullmatch(r"[A-Z0-9/.\-]{4,60}", licence_number):
        raise BilyonError("Check the licence number", code="LICENCE_INVALID")
    if len(legal_name.strip()) < 2:
        raise BilyonError("Type the name exactly as it is on the licence", code="INVALID_NAME")
    image, kind = _photo(document_base64, "trade licence", "LICENCE_PHOTO")
    c = BusinessCheck(merchant=m, submitted_by=owner, legal_name=legal_name.strip()[:120], tax_id=tax_id,
                      licence_number=licence_number, licence_type=kind)
    c.seal_licence(image)
    c.save()
    twin = BusinessCheck.objects.filter(tax_id=tax_id).exclude(merchant=m).first()
    if twin is not None:  # the same licence behind two shops with different owners
        RiskCase.objects.create(user=owner, rule="shared_tax_id", decision="FLAG", score=80, amount=0, currency="ETB",
                                detail={"other_merchant": str(twin.merchant_id), "check": str(c.id)})
    security.record(owner, "PROFILE_UPDATED", request, business_check=str(m.id))
    return c


def review_business(staff: User, check_id: uuid.UUID, approve: bool, reason: str = "", request: Any = None
                    ) -> BusinessCheck:
    require_staff(staff)
    with transaction.atomic():
        c = (BusinessCheck.objects.select_for_update(of=("self",)).select_related("merchant__owner")
             .filter(id=check_id).first())
        if c is None:
            raise NotFound("Check not found", code="BUSINESS_CHECK_NOT_FOUND")
        if c.status != BusinessCheck.Status.PENDING:
            raise Conflict("Already reviewed", code="BUSINESS_CHECK_REVIEWED")
        if staff.id in (c.merchant.owner_id, c.submitted_by_id):
            raise Forbidden("You can't review your own business", code="SELF_REVIEW")
        if not approve and not reason.strip():
            raise BilyonError("Give the owner a reason", code="REASON_REQUIRED")
        c.status = BusinessCheck.Status.APPROVED if approve else BusinessCheck.Status.REJECTED
        c.reviewer, c.reviewed_at, c.rejection_reason = staff, timezone.now(), "" if approve else reason.strip()[:200]
        c.save()
        if approve:
            Merchant.objects.filter(id=c.merchant_id).update(verified_at=timezone.now(), tax_id=c.tax_id)
        audit(staff, "business.approve" if approve else "business.reject", "merchant", c.merchant_id, request,
              check=str(c.id), reason=reason)
        publish(c.merchant.owner_id, "business.checked", {
            "merchant_id": str(c.merchant_id), "merchant": c.merchant.name, "status": c.status.lower(),
            "reason": c.rejection_reason})
    return c


# --- freezing -----------------------------------------------------------------------------------------------------
def set_frozen(staff: User, user_id: uuid.UUID, frozen: bool, reason: str, request: Any = None) -> User:
    require_staff(staff)
    if frozen and not reason.strip():
        raise BilyonError("A reason is required to freeze an account", code="REASON_REQUIRED")
    with transaction.atomic():
        u = User.objects.select_for_update().get(id=user_id)
        if u.id == staff.id:
            raise Forbidden("You can't freeze yourself", code="SELF_ACTION")
        u.frozen_at, u.frozen_reason = (timezone.now(), reason.strip()[:200]) if frozen else (None, "")
        u.save(update_fields=["frozen_at", "frozen_reason"])
        audit(staff, "user.freeze" if frozen else "user.unfreeze", "user", u.id, request, reason=reason)
        security.record(u, "DEVICE_FROZEN" if frozen else "PROFILE_UPDATED", request, account_frozen=frozen)
    return u


def resolve_case(
    staff: User, case_id: uuid.UUID, resolution: str, freeze: bool = False, request: Any = None
) -> RiskCase:
    require_staff(staff)
    with transaction.atomic():
        case = RiskCase.objects.select_for_update().filter(id=case_id).first()
        if case is None:
            raise NotFound("Case not found", code="CASE_NOT_FOUND")
        if case.status == RiskCase.Status.CLOSED:
            raise Conflict("Case already closed", code="CASE_CLOSED")
        case.status, case.resolution = RiskCase.Status.CLOSED, (resolution or "reviewed").strip()[:200]
        case.resolved_by, case.resolved_at = staff, timezone.now()
        case.save()
        audit(staff, "case.close", "risk_case", case.id, request, resolution=case.resolution, freeze=freeze)
    if freeze:
        set_frozen(staff, case.user_id, True, f"Risk case {str(case.id)[:8]}: {case.rule}", request)
    return case


# --- maker-checker adjustments ------------------------------------------------------------------------------------
def request_adjustment(
    staff: User, user_id: uuid.UUID, currency: str, amount: int, reason: str, request: Any = None
) -> Adjustment:
    require_staff(staff)
    if amount == 0 or abs(amount) > 100_000_000:
        raise BilyonError("Amount must be non-zero and at most 1,000,000.00", code="INVALID_AMOUNT")
    if len(reason.strip()) < 10:
        raise BilyonError("Explain the adjustment (at least 10 characters)", code="REASON_REQUIRED")
    if not User.objects.filter(id=user_id).exists():
        raise NotFound("User not found", code="USER_NOT_FOUND")
    adj = Adjustment.objects.create(
        user_id=user_id,
        currency=validate_currency(currency),
        amount=amount,
        reason=reason.strip()[:200],
        requested_by=staff,
    )
    audit(
        staff,
        "adjustment.request",
        "adjustment",
        adj.id,
        request,
        user=str(user_id),
        amount=amount,
        currency=currency,
        reason=reason,
    )
    return adj


def decide_adjustment(staff: User, adj_id: uuid.UUID, approve: bool, request: Any = None) -> Adjustment:
    """The second pair of eyes. The requester can never approve their own adjustment."""
    require_staff(staff)
    with transaction.atomic():
        adj = Adjustment.objects.select_for_update().filter(id=adj_id).first()
        if adj is None:
            raise NotFound("Adjustment not found", code="ADJUSTMENT_NOT_FOUND")
        if adj.status != Adjustment.Status.PENDING:
            raise Conflict("Already decided", code="ADJUSTMENT_DECIDED")
        if adj.requested_by_id == staff.id:
            raise Forbidden("Another staff member must approve this adjustment", code="MAKER_CHECKER")
        adj.status = Adjustment.Status.APPROVED if approve else Adjustment.Status.REJECTED
        adj.decided_by, adj.decided_at = staff, timezone.now()
        if approve:
            wallet = ledger.wallet(adj.user_id, adj.currency)
            pool = ledger.system(AccountKind.ADJUSTMENTS, adj.currency)
            src, dst = (pool, wallet) if adj.amount > 0 else (wallet, pool)
            adj.entry, _ = ledger.transfer(
                source=src,
                destination=dst,
                amount=abs(adj.amount),
                kind="ADJUSTMENT",
                idempotency_key=f"adjustment:{adj.id}",
                description=adj.reason,
                metadata={"adjustment_id": str(adj.id), "reason": adj.reason},
            )
        adj.save()
        audit(
            staff,
            "adjustment.approve" if approve else "adjustment.reject",
            "adjustment",
            adj.id,
            request,
            amount=adj.amount,
            currency=adj.currency,
        )
    return adj
