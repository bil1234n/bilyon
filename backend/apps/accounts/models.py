from __future__ import annotations

import secrets
import uuid

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.db.models import Q
from django.utils.crypto import salted_hmac


class UserManager(BaseUserManager["User"]):
    use_in_migrations = True

    def create_user(self, handle: str, display_name: str = "", **extra: object) -> User:
        user = self.model(handle=handle.lower(), display_name=display_name or handle, **extra)
        user.set_unusable_password()  # customers authenticate with passkeys only
        user.save(using=self._db)
        return user

    def create_superuser(self, handle: str, password: str | None = None, **extra: object) -> User:
        """Staff accounts for the Django admin (password + optional SSO); never used by the mobile app."""
        user = self.model(handle=handle.lower(), display_name=handle, is_staff=True, is_superuser=True, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user


def _user_handle() -> bytes:
    return secrets.token_bytes(32)


class User(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    handle = models.CharField(max_length=32, unique=True)
    display_name = models.CharField(max_length=80)
    webauthn_user_handle = models.BinaryField(max_length=64, unique=True, default=_user_handle, editable=False)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    # Phone + PIN sign-in. Phone is E.164; the PIN is peppered and stretched with Argon2id (see pins.py).
    phone = models.CharField(max_length=16, unique=True, null=True, blank=True)
    pin_hash = models.CharField(max_length=200, blank=True, default="")
    pin_failed_attempts = models.PositiveSmallIntegerField(default=0)
    pin_lockouts = models.PositiveSmallIntegerField(default=0)
    pin_locked_until = models.DateTimeField(null=True, blank=True)
    pin_reset_at = models.DateTimeField(null=True, blank=True)
    pin_reset_device_id = models.UUIDField(null=True, blank=True)  # the phone that did it (told to the others)
    # Confirm every payment with PIN / biometrics (telebirr behaviour), not only above the step-up threshold.
    always_confirm = models.BooleanField(default=False)
    # KYC tier: 0 basic (phone verified), 1 verified ID, 2 full (ID + document + address). Sets spending limits.
    kyc_level = models.PositiveSmallIntegerField(default=0)
    # Frozen by operations (fraud / compliance): can still sign in and receive, cannot send.
    frozen_at = models.DateTimeField(null=True, blank=True)
    frozen_reason = models.CharField(max_length=200, blank=True, default="")
    # Set when the owner froze it themselves. Only the same phone (or support) can undo that, so a thief who took
    # over the number can't.
    frozen_by_device_id = models.UUIDField(null=True, blank=True)
    # Authenticator-app codes for the web dashboard and staff console. The secret is sealed (core/crypto/vault.py).
    totp_secret = models.CharField(max_length=200, blank=True, default="")
    totp_enabled_at = models.DateTimeField(null=True, blank=True)
    totp_last_step = models.BigIntegerField(default=0)
    totp_backup_hashes = models.JSONField(default=list, blank=True)
    web_epoch = models.PositiveIntegerField(default=0)  # raised to sign every browser session out at once
    sms_receipts = models.BooleanField(default=False)  # text me when money arrives / a bill is paid

    USERNAME_FIELD = "handle"
    REQUIRED_FIELDS: list[str] = []
    objects = UserManager()

    class Meta:
        db_table = "users"
        constraints = [models.CheckConstraint(condition=Q(handle__regex=r"^[a-z0-9_]{3,32}$"),
                                              name="ck_users_handle_format")]

    def __str__(self) -> str:
        return f"@{self.handle}"

    def _get_session_auth_hash(self, secret: str | None = None) -> str:
        """Dashboard cookies stop working the moment the PIN changes, the account is frozen, or "sign out everywhere"
        is used: all three are part of the hash Django checks on every request."""
        state = f"{self.password}|{self.pin_hash}|{self.web_epoch}|{self.frozen_at}"
        return salted_hmac("bilyon.web-session", state, secret=secret, algorithm="sha256").hexdigest()


class WebAuthnCredential(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="credentials")
    credential_id = models.BinaryField(unique=True)
    public_key = models.BinaryField()  # COSE_Key
    sign_count = models.BigIntegerField(default=0)
    transports = models.JSONField(default=list)
    aaguid = models.CharField(max_length=64, blank=True, default="")
    backed_up = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "webauthn_credentials"

    def __str__(self) -> str:
        return f"passkey {self.aaguid or self.id} of {self.user_id}"


class AuthChallenge(models.Model):
    class Purpose(models.TextChoices):
        REGISTER = "register"
        LOGIN = "login"
        STEP_UP = "step_up"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    purpose = models.CharField(max_length=16, choices=Purpose.choices)
    challenge = models.BinaryField(unique=True)
    intent_hash = models.CharField(max_length=64, null=True, blank=True)
    pending_handle = models.CharField(max_length=32, null=True, blank=True)
    pending_display_name = models.CharField(max_length=80, null=True, blank=True)
    pending_user_handle = models.BinaryField(max_length=64, null=True, blank=True)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "auth_challenges"
        indexes = [models.Index(fields=["expires_at"])]

    def __str__(self) -> str:
        return f"{self.purpose} challenge {self.id}"


class SecurityEvent(models.Model):
    """Customer-visible security timeline (Profile -> Security activity) and an operator audit trail."""

    class Kind(models.TextChoices):
        REGISTERED = "REGISTERED"
        LOGIN = "LOGIN"
        STEP_UP = "STEP_UP"
        PROFILE_UPDATED = "PROFILE_UPDATED"
        PASSKEY_REMOVED = "PASSKEY_REMOVED"
        PIN_SET = "PIN_SET"
        PIN_CHANGED = "PIN_CHANGED"
        PIN_RESET = "PIN_RESET"
        PIN_FAILED = "PIN_FAILED"
        PIN_LOCKED = "PIN_LOCKED"
        PHONE_LINKED = "PHONE_LINKED"
        DEVICE_TRUSTED = "DEVICE_TRUSTED"
        DEVICE_UNTRUSTED = "DEVICE_UNTRUSTED"
        SESSION_REVOKED = "SESSION_REVOKED"
        DEVICE_REGISTERED = "DEVICE_REGISTERED"
        DEVICE_REVOKED = "DEVICE_REVOKED"
        DEVICE_FROZEN = "DEVICE_FROZEN"
        BIOMETRICS_ON = "BIOMETRICS_ON"
        BIOMETRICS_OFF = "BIOMETRICS_OFF"
        ACCOUNT_FROZEN = "ACCOUNT_FROZEN"
        ACCOUNT_UNFROZEN = "ACCOUNT_UNFROZEN"
        OFFLINE_LOADED = "OFFLINE_LOADED"
        GUEST_PAY_ON = "GUEST_PAY_ON"
        GUEST_PAY_OFF = "GUEST_PAY_OFF"
        GUEST_PAY_USED = "GUEST_PAY_USED"
        WEB_LOGIN_APPROVED = "WEB_LOGIN_APPROVED"
        TWO_FACTOR_ON = "TWO_FACTOR_ON"
        TWO_FACTOR_OFF = "TWO_FACTOR_OFF"

    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="security_events")
    kind = models.CharField(max_length=24, choices=Kind.choices)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True, default="")
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "security_events"
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.kind} @{self.user_id}"


class OtpChallenge(models.Model):
    """A one-time SMS code. The code itself is never stored, only an HMAC of it bound to this row."""

    class Purpose(models.TextChoices):
        SIGN_IN = "sign_in"      # new user, or existing user on a new device
        RESET_PIN = "reset_pin"
        LINK_PHONE = "link_phone"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    phone = models.CharField(max_length=16, db_index=True)
    purpose = models.CharField(max_length=16, choices=Purpose.choices)
    code_mac = models.CharField(max_length=64)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True, blank=True)
    ticket_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "otp_challenges"

    def __str__(self) -> str:
        return f"{self.purpose} OTP for {self.phone}"


class TrustedDevice(models.Model):
    """A phone that completed SMS verification. PIN sign-in only works from a trusted phone, and the phone proves
    itself with a key generated in its security chip, so a leaked PIN or a stolen token is useless elsewhere."""

    class KeyLevel(models.TextChoices):
        STRONGBOX = "strongbox"  # separate security chip (Android StrongBox)
        TEE = "tee"              # trusted execution environment
        ENCLAVE = "enclave"      # Apple Secure Enclave
        SOFTWARE = "software"    # simulator, browser demo or a very old phone

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="trusted_devices")
    device_id = models.CharField(max_length=64)  # client-generated install id
    public_key = models.BinaryField(null=True)  # 65-byte P-256 point; signs every request
    key_level = models.CharField(max_length=12, choices=KeyLevel.choices, default=KeyLevel.SOFTWARE)
    # A second key that the phone only uses after a fingerprint / face match (invalidated if fingers are added).
    bio_public_key = models.BinaryField(null=True, blank=True)
    bio_enabled_at = models.DateTimeField(null=True, blank=True)
    pin_checked_at = models.DateTimeField(null=True, blank=True)  # last time the PIN itself was typed here
    name = models.CharField(max_length=80, blank=True, default="")
    platform = models.CharField(max_length=16, blank=True, default="")
    signals = models.JSONField(default=dict, blank=True)  # what the app reported about the phone (rooted, ...)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "trusted_devices"
        constraints = [models.UniqueConstraint(fields=["user", "device_id"], condition=Q(revoked_at__isnull=True),
                                               name="uq_trusted_device_active")]

    def __str__(self) -> str:
        return f"{self.name or self.device_id} of {self.user_id}"


class AuthSession(models.Model):
    """Server-side record of every issued session token, so sessions can be listed and revoked."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sessions")
    device = models.ForeignKey(TrustedDevice, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    method = models.CharField(max_length=16)  # passkey | pin | bio
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "auth_sessions"
        indexes = [models.Index(fields=["user", "-created_at"])]

    def __str__(self) -> str:
        return f"{self.method} session {self.id}"

    @property
    def device_key(self) -> bytes | None:
        """The key every request in this session must be signed with (None for browser and passkey sessions)."""
        return bytes(self.device.public_key) if self.device and self.device.public_key else None


class WebLogin(models.Model):
    """"Sign in with the Bilyon app": the browser shows a QR code and a two-digit number; the phone scans it, picks
    the same number and confirms with PIN or biometrics. Nothing secret is ever typed into the browser."""

    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        DENIED = "DENIED"
        USED = "USED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    browser_hash = models.CharField(max_length=64)  # sha256 of a random value only that browser holds
    number = models.PositiveSmallIntegerField()     # shown in the browser, picked on the phone
    attempts = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "web_logins"

    def __str__(self) -> str:
        return f"web login {self.id} [{self.status}]"
