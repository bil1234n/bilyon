"""FIDO2 / WebAuthn Relying Party: registration, login and payment step-up assertions.

* Challenges are single-use, purpose-scoped and expire after 5 minutes.
* A challenge is consumed in its own committed transaction *before* verification, so a failed attempt
  burns it and it can never be retried.
* Step-up challenges carry SHA-256 of the exact payment intent, so one biometric approval cannot be
  replayed for a different payment.
* Sign-counter regression (a cloned authenticator) is rejected.
"""
from __future__ import annotations

import json
import re
import secrets
import unicodedata
import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes
from webauthn.helpers.exceptions import InvalidAuthenticationResponse, InvalidRegistrationResponse
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from apps.accounts.models import AuthChallenge, User, WebAuthnCredential
from apps.core.errors import BilyonError, Conflict, NotFound, Unauthorized

CHALLENGE_TTL = timedelta(minutes=5)
_HANDLE = re.compile(r"[a-z0-9_]{3,32}")


def normalize_handle(handle: str) -> str:
    h = handle.strip().lstrip("@").lower()
    if not _HANDLE.fullmatch(h):
        raise BilyonError("Handle must be 3-32 chars of a-z, 0-9 or _", code="INVALID_HANDLE")
    return h


# Names that would let someone pose as us, a bank or a telecom on the payment screen.
_IMPOSTOR = re.compile(r"\b(bilyon|tele\s*birr|ethio\s*telecom|safaricom|m-?pesa|cbe|commercial bank|awash|dashen|"
                       r"national bank|nbe|support|help\s*desk|customer (care|service)|admin(istrator)?|official|"
                       r"security team|police|revenues)\b", re.IGNORECASE)


def check_public_name(name: str) -> str:
    """The name strangers see before they pay you. Businesses get theirs checked separately (KYB)."""
    clean = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", name or "")).strip()[:80]
    if not clean or any(unicodedata.category(c) in ("Cc", "Cf", "Co", "Cn") for c in clean):
        raise BilyonError("Enter your name", code="INVALID_NAME")
    if _IMPOSTOR.search(clean):
        raise BilyonError("Use your own name. This one could be mistaken for a company or for Bilyon.",
                          code="NAME_NOT_ALLOWED")
    return clean


def get_user_by_handle(handle: str) -> User:
    try:
        return User.objects.get(handle=normalize_handle(handle), is_active=True)
    except User.DoesNotExist as exc:
        raise NotFound("User not found", code="USER_NOT_FOUND") from exc


def _rp() -> dict[str, Any]:
    return settings.BILYON


def consume_challenge(challenge_id: uuid.UUID, purpose: str) -> AuthChallenge:
    """Atomically mark the challenge used and commit, independent of what happens next."""
    with transaction.atomic():
        ch = AuthChallenge.objects.select_for_update().filter(id=challenge_id).first()
        if ch is None or ch.purpose != purpose:
            raise Unauthorized("Unknown challenge", code="CHALLENGE_INVALID")
        if ch.consumed_at is not None:
            raise Unauthorized("Challenge already used", code="CHALLENGE_REPLAYED")
        if ch.expires_at <= timezone.now():
            raise Unauthorized("Challenge expired", code="CHALLENGE_EXPIRED")
        ch.consumed_at = timezone.now()
        ch.save(update_fields=["consumed_at"])
    return ch


def registration_options(handle: str, display_name: str) -> dict[str, Any]:
    rp = _rp()
    handle = normalize_handle(handle)
    display_name = check_public_name(display_name)
    if User.objects.filter(handle=handle).exists():
        raise Conflict("Handle already taken", code="HANDLE_TAKEN")
    user_handle = secrets.token_bytes(32)
    opts = generate_registration_options(
        rp_id=rp["RP_ID"], rp_name=rp["RP_NAME"], user_name=handle, user_id=user_handle,
        user_display_name=display_name,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED, user_verification=UserVerificationRequirement.REQUIRED),
    )
    ch = AuthChallenge.objects.create(
        purpose=AuthChallenge.Purpose.REGISTER, challenge=opts.challenge, pending_handle=handle,
        pending_display_name=display_name, pending_user_handle=user_handle,
        expires_at=timezone.now() + CHALLENGE_TTL)
    return {"challenge_id": str(ch.id), "public_key": json.loads(options_to_json(opts))}


def verify_registration(challenge_id: uuid.UUID, credential: dict[str, Any]) -> User:
    from apps.ledger import services as ledger

    rp = _rp()
    ch = consume_challenge(challenge_id, AuthChallenge.Purpose.REGISTER)
    try:
        v = verify_registration_response(credential=credential, expected_challenge=bytes(ch.challenge),
                                         expected_rp_id=rp["RP_ID"], expected_origin=rp["RP_ORIGINS"],
                                         require_user_verification=True)
    except InvalidRegistrationResponse as exc:
        raise Unauthorized(f"Registration rejected: {exc}", code="WEBAUTHN_REGISTRATION_FAILED") from exc
    with transaction.atomic():
        if User.objects.filter(handle=ch.pending_handle).exists():
            raise Conflict("Handle already taken", code="HANDLE_TAKEN")
        if WebAuthnCredential.objects.filter(credential_id=v.credential_id).exists():
            raise Conflict("Credential already registered", code="CREDENTIAL_EXISTS")
        user = User.objects.create_user(handle=ch.pending_handle or "",
                                        display_name=ch.pending_display_name or "",
                                        webauthn_user_handle=bytes(ch.pending_user_handle or b""))
        WebAuthnCredential.objects.create(
            user=user, credential_id=v.credential_id, public_key=v.credential_public_key, sign_count=v.sign_count,
            transports=list((credential.get("response") or {}).get("transports") or []), aaguid=v.aaguid,
            backed_up=v.credential_backed_up)
        ledger.wallet(user.id, settings.BILYON["HOME_CURRENCY"])
    return user


def _assertion_options(*, user: User | None, purpose: str, intent_hash: str | None = None) -> dict[str, Any]:
    allow: list[PublicKeyCredentialDescriptor] = []
    if user is not None:
        allow = [PublicKeyCredentialDescriptor(id=bytes(c.credential_id)) for c in user.credentials.all()]
    opts = generate_authentication_options(rp_id=_rp()["RP_ID"], allow_credentials=allow,
                                           user_verification=UserVerificationRequirement.REQUIRED)
    ch = AuthChallenge.objects.create(purpose=purpose, user=user, challenge=opts.challenge, intent_hash=intent_hash,
                                      expires_at=timezone.now() + CHALLENGE_TTL)
    return {"challenge_id": str(ch.id), "public_key": json.loads(options_to_json(opts))}


def login_options(handle: str | None) -> dict[str, Any]:
    user = get_user_by_handle(handle) if handle else None
    return _assertion_options(user=user, purpose=AuthChallenge.Purpose.LOGIN)


def step_up_options(user: User, intent_hash: str) -> dict[str, Any]:
    return _assertion_options(user=user, purpose=AuthChallenge.Purpose.STEP_UP, intent_hash=intent_hash)


def verify_assertion(challenge_id: uuid.UUID, credential: dict[str, Any], purpose: str) -> tuple[User, AuthChallenge]:
    rp = _rp()
    ch = consume_challenge(challenge_id, purpose)
    raw_id = credential.get("rawId") or credential.get("id")
    if not isinstance(raw_id, str):
        raise Unauthorized("Missing credential id", code="WEBAUTHN_ASSERTION_FAILED")
    with transaction.atomic():
        try:
            cred = WebAuthnCredential.objects.select_for_update().select_related("user").get(
                credential_id=base64url_to_bytes(raw_id))
        except (WebAuthnCredential.DoesNotExist, ValueError) as exc:
            raise Unauthorized("Unknown credential", code="WEBAUTHN_ASSERTION_FAILED") from exc
        if ch.user_id is not None and ch.user_id != cred.user_id:
            raise Unauthorized("Credential does not belong to this user", code="WEBAUTHN_ASSERTION_FAILED")
        try:
            v = verify_authentication_response(
                credential=credential, expected_challenge=bytes(ch.challenge), expected_rp_id=rp["RP_ID"],
                expected_origin=rp["RP_ORIGINS"], credential_public_key=bytes(cred.public_key),
                credential_current_sign_count=cred.sign_count, require_user_verification=True)
        except InvalidAuthenticationResponse as exc:
            raise Unauthorized(f"Assertion rejected: {exc}", code="WEBAUTHN_ASSERTION_FAILED") from exc
        cred.sign_count = v.new_sign_count
        cred.last_used_at = timezone.now()
        cred.save(update_fields=["sign_count", "last_used_at"])
    if not cred.user.is_active:
        raise Unauthorized("Account is not active", code="ACCOUNT_LOCKED")
    return cred.user, ch
