"""Face or fingerprint checks by somebody who actually has the person's face or fingerprint on file.

A phone's own sensor can't do this: it only knows the fingers of the phone's owner, and neither Android nor iPhone
gives an app the image. So a customer standing at a stranger's phone is checked by the national ID service (Fayda),
through its eSignet sign-in: the phone opens eSignet, the person looks into the camera (or uses a registered
fingerprint reader), and we get back a signed statement with a number that is always the same for that person and us.

Providers: "fayda" (needs a relying-party registration with NIDP), "sandbox" (development), or none (SMS code only).
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx
import jwt
from django.conf import settings
from django.core.cache import cache

from apps.core.errors import BilyonError


@dataclass(frozen=True)
class Started:
    nonce: str
    verifier: str
    url: str | None  # open this in the browser; None: the app shows its own (sandbox) step


class Provider(Protocol):
    name: str

    def start(self, state: str) -> Started: ...

    def finish(self, code: str, nonce: str, verifier: str) -> str:
        """The person's number at this provider. Raises BilyonError when the check didn't succeed."""


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class Sandbox:
    name = "sandbox"

    def start(self, state: str) -> Started:
        return Started(secrets.token_urlsafe(16), "", None)

    def finish(self, code: str, nonce: str, verifier: str) -> str:
        if not code.startswith("face:"):
            raise BilyonError("The face didn't match", code="FACE_NOT_MATCHED")
        return code


class Fayda:
    """OpenID Connect against eSignet: PKCE, a signed client assertion instead of a password, and a pinned
    authentication class so that the person must have used face or fingerprint, not just an SMS code."""

    name = "fayda"

    @property
    def cfg(self) -> dict[str, Any]:
        return settings.BILYON["FAYDA"]

    def start(self, state: str) -> Started:
        c = self.cfg
        verifier, challenge = _pkce()
        nonce = secrets.token_urlsafe(24)
        query = {
            "client_id": c["CLIENT_ID"],
            "response_type": "code",
            "scope": "openid",
            "redirect_uri": c["REDIRECT_URI"],
            "acr_values": c["ACR_VALUES"],
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "display": "touch",
            "prompt": "login",
            "ui_locales": "en am",
        }
        return Started(nonce, verifier, f"{c['AUTHORIZE_URL']}?{urlencode(query)}")

    def _assertion(self) -> str:
        c, now = self.cfg, int(time.time())
        return jwt.encode(
            {
                "iss": c["CLIENT_ID"],
                "sub": c["CLIENT_ID"],
                "aud": c["TOKEN_URL"],
                "iat": now,
                "exp": now + 120,
                "jti": uuid.uuid4().hex,
            },
            c["PRIVATE_KEY"],
            algorithm="RS256",
            headers={"kid": c["KEY_ID"]} if c["KEY_ID"] else None,
        )

    def _keys(self) -> dict[str, Any]:
        found = cache.get("fayda:jwks")
        if found is None:
            r = httpx.get(self.cfg["JWKS_URL"], timeout=10)
            r.raise_for_status()
            found = r.json()
            cache.set("fayda:jwks", found, 3600)
        return found

    def finish(self, code: str, nonce: str, verifier: str) -> str:
        c = self.cfg
        try:
            r = httpx.post(
                c["TOKEN_URL"],
                timeout=15,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": c["REDIRECT_URI"],
                    "client_id": c["CLIENT_ID"],
                    "code_verifier": verifier,
                    "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                    "client_assertion": self._assertion(),
                },
            )
            r.raise_for_status()
            token = r.json()["id_token"]
            kid = jwt.get_unverified_header(token).get("kid")
            key = next(jwt.PyJWK(k).key for k in self._keys()["keys"] if kid in (None, k.get("kid")))
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256", "ES256"],
                audience=c["CLIENT_ID"],
                issuer=c["ISSUER"],
                options={"require": ["exp", "iat", "sub", "nonce"]},
                leeway=30,
            )
        except (httpx.HTTPError, jwt.PyJWTError, KeyError, StopIteration, ValueError) as exc:
            raise BilyonError(
                "We couldn't confirm that with the ID service", code="IDENTITY_UNAVAILABLE", status_code=502
            ) from exc
        if not secrets.compare_digest(str(claims["nonce"]), nonce):
            raise BilyonError("That check belongs to somebody else", code="IDENTITY_REPLAYED")
        if c["ACR_VALUES"] and claims.get("acr") not in c["ACR_VALUES"].split():
            raise BilyonError("Use your face or fingerprint for this check", code="IDENTITY_TOO_WEAK")
        return str(claims["sub"])


_PROVIDERS: dict[str, type] = {"sandbox": Sandbox, "fayda": Fayda}


def provider() -> Provider | None:
    name = settings.BILYON["IDENTITY_PROVIDER"]
    return _PROVIDERS[name]() if name in _PROVIDERS else None
