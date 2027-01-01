"""Merchant team members and role-based dashboard permissions (like Stripe's team roles)."""

from __future__ import annotations

from typing import Any

from django.db import transaction

from apps.accounts.models import User
from apps.accounts.phone import normalize_phone
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound
from apps.events.publisher import publish
from apps.merchants.models import Merchant, MerchantMember, TeamActivity

Role = MerchantMember.Role
OWNER = "OWNER"
ROLE_LABELS = {OWNER: "Owner", **{k: str(v) for k, v in Role.choices}}

# permission -> roles that have it (the owner has all)
PERMISSIONS: dict[str, set[str]] = {
    "view": {Role.ADMIN, Role.DEVELOPER, Role.SUPPORT, Role.CASHIER, Role.VIEWER},
    "accept": {Role.ADMIN, Role.SUPPORT, Role.CASHIER},  # take payments at the till (touch, QR, guest)
    "refund": {Role.ADMIN, Role.SUPPORT},  # refunds, cancel, simulate
    "disputes": {Role.ADMIN, Role.SUPPORT},  # respond to / accept disputes
    "billing": {Role.ADMIN, Role.SUPPORT},  # payment requests, links, invoices, plans
    "payouts": {Role.ADMIN},
    "developers": {Role.ADMIN, Role.DEVELOPER},  # API keys, webhooks, logs
    "settings": {Role.ADMIN},
    "team": {Role.ADMIN},
}
ROLE_SUMMARY = {
    OWNER: "Everything, including closing the business",
    Role.ADMIN: "Everything except changing the owner",
    Role.DEVELOPER: "API keys, webhooks and logs; can view payments",
    Role.SUPPORT: "Refunds, disputes, invoices and links; can view payments",
    Role.CASHIER: "Takes payments at the till; can view payments, can't refund",
    Role.VIEWER: "Can view everything, change nothing",
}


def businesses_for(user: User) -> list[tuple[Merchant, str]]:
    out: list[tuple[Merchant, str]] = []
    own = Merchant.objects.filter(owner=user).first()
    if own:
        out.append((own, OWNER))
    for mm in MerchantMember.objects.filter(user=user).select_related("merchant").order_by("created_at"):
        out.append((mm.merchant, mm.role))
    return out


def role_of(user: User, m: Merchant) -> str | None:
    if m.owner_id == user.id:
        return OWNER
    return MerchantMember.objects.filter(merchant=m, user=user).values_list("role", flat=True).first()


def can(role: str | None, perm: str) -> bool:
    return role == OWNER or (role is not None and role in PERMISSIONS.get(perm, set()))


def require(role: str | None, perm: str) -> None:
    if not can(role, perm):
        raise Forbidden(
            "Your role doesn't allow this. Ask the business owner or an administrator.", code="ROLE_FORBIDDEN"
        )


def log(m: Merchant, actor: User | None, action: str, summary: str) -> None:
    TeamActivity.objects.create(merchant=m, actor=actor, action=action, summary=summary[:200])


def invite(m: Merchant, actor: User, actor_role: str, phone: str, role: str) -> MerchantMember:
    require(actor_role, "team")
    role = role.upper()
    if role not in Role.values:
        raise BilyonError("Choose a role", code="ROLE_INVALID")
    try:
        number = normalize_phone(phone)
    except BilyonError as exc:
        raise BilyonError("Enter a valid Ethiopian phone number", code="PHONE_INVALID") from exc
    user = User.objects.filter(phone=number).first()
    if user is None:
        raise NotFound(
            "No Bilyon account uses that number. Ask them to sign up in the app first.", code="USER_NOT_FOUND"
        )
    if user.id == m.owner_id:
        raise Conflict("That's the owner", code="ALREADY_MEMBER")
    with transaction.atomic():
        mm, created = MerchantMember.objects.get_or_create(
            merchant=m, user=user, defaults={"role": role, "invited_by": actor}
        )
        if not created:
            raise Conflict(f"{user.display_name} is already on the team", code="ALREADY_MEMBER")
        log(m, actor, "team.invite", f"Added {user.display_name} as {ROLE_LABELS[role]}")
        publish(user.id, "team.invited", {"merchant": m.name, "role": ROLE_LABELS[role]}, notify=True)
    return mm


def change_role(m: Merchant, actor: User, actor_role: str, member_id: Any, role: str) -> MerchantMember:
    require(actor_role, "team")
    role = role.upper()
    if role not in Role.values:
        raise BilyonError("Choose a role", code="ROLE_INVALID")
    mm = MerchantMember.objects.select_related("user").filter(merchant=m, id=member_id).first()
    if mm is None:
        raise NotFound("Team member not found", code="NOT_FOUND")
    if mm.user_id == actor.id:
        raise Conflict("You can't change your own role", code="OWN_ROLE")
    mm.role = role
    mm.save(update_fields=["role"])
    log(m, actor, "team.role", f"{mm.user.display_name} is now {ROLE_LABELS[role]}")
    return mm


def remove(m: Merchant, actor: User, actor_role: str, member_id: Any) -> None:
    mm = MerchantMember.objects.select_related("user").filter(merchant=m, id=member_id).first()
    if mm is None:
        raise NotFound("Team member not found", code="NOT_FOUND")
    if mm.user_id != actor.id:  # anyone may leave; removing others needs the team permission
        require(actor_role, "team")
    mm.delete()
    log(m, actor, "team.remove", f"Removed {mm.user.display_name}")
