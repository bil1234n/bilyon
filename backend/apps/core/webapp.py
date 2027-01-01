"""Trying Bilyon out in a browser: a start page at /, the app itself at /app/, and two phones side by side at /app/duo.

The files in backend/webapp are built from mobile/ with `npm run web`. They are the real app, with stand-ins for what a
browser doesn't have (security chip, NFC, Bluetooth). Production answers 404 here and sends / to the dashboard; an online
test system shows them, with a PIN and a test code that only its owner hands out.
"""
from __future__ import annotations

import json
import mimetypes
import time
import uuid
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseNotFound, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

FOLDER = Path(settings.BASE_DIR) / "webapp"
_TYPES = {".js": "text/javascript; charset=utf-8", ".html": "text/html; charset=utf-8", ".ttf": "font/ttf"}


def _on() -> bool:
    return bool(settings.BILYON["WEB_APP"])


@xframe_options_exempt
@require_GET
def app_file(request: HttpRequest, name: str) -> HttpResponse:
    if not _on():
        raise Http404
    path = (FOLDER / name).resolve()
    if FOLDER.resolve() not in path.parents or not path.is_file():
        if name == "index.html":
            return HttpResponseNotFound("Build the browser version first: cd mobile, npm install, npm run web")
        raise Http404
    kind = _TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    r = HttpResponse(path.read_bytes(), content_type=kind)
    r["Cache-Control"] = "no-cache" if path.suffix in (".html", ".js") else "public, max-age=86400"
    r.frame_ancestors = "'self'"  # type: ignore[attr-defined]  # the two-phone page frames the app twice
    return r


@require_GET
def start_page(request: HttpRequest) -> HttpResponse:
    if not _on():
        return redirect("dash:overview")
    from apps.accounts.models import User

    return render(request, "pages/start.html", {"demo": User.objects.filter(handle="kaldis").exists(),
                                                 "app": (FOLDER / "index.html").is_file()})


@require_GET
def try_checkout(request: HttpRequest) -> HttpResponse:
    """A fresh payment to the demo coffee shop, so there is always a checkout page to look at."""
    from apps.merchants import services
    from apps.merchants.models import Merchant

    m = Merchant.objects.filter(owner__handle="kaldis").first() if _on() else None
    if m is None:
        raise Http404
    p = services.initialize(m, amount=125_000, currency="ETB", title="Two bags of Yirgacheffe",
                            description="Whole beans, 500 g each")
    return redirect(f"/checkout/{p.id}")


MENU = {"buna": ("Buna", 2_500), "macchiato": ("Macchiato", 3_500), "shai": ("Shai", 1_500), "spris": ("Spris", 6_000)}
_shop_key: ec.EllipticCurvePrivateKey | None = None


@csrf_exempt  # nobody is signed in here: this plays the coffee shop's own server
@require_POST
def try_order(request: HttpRequest) -> HttpResponse:
    """An order in the demo mini-app: what a partner's server does before the app asks for the money."""
    from apps.accounts.models import User
    from apps.core.crypto import cose
    from apps.core.crypto.tokens import b64u
    from apps.miniapps import services
    from apps.miniapps.models import MiniApp

    global _shop_key
    owner = User.objects.filter(handle="kaldis").first() if _on() else None
    try:
        name, price = MENU[json.loads(request.body)["item"]]
    except (ValueError, KeyError, TypeError):
        owner = None
    if owner is None:
        raise Http404
    if _shop_key is None:
        _shop_key = ec.generate_private_key(ec.SECP256R1())
    app, _ = MiniApp.objects.update_or_create(owner=owner, name="Kaldi's Coffee", defaults={
        "public_key": _shop_key.public_key().public_bytes(serialization.Encoding.X962,
                                                          serialization.PublicFormat.UncompressedPoint),
        "scopes": sorted(services.ALLOWED_SCOPES), "is_active": True})
    order = {"external_ref": f"order-{uuid.uuid4().hex[:12]}", "amount": price, "currency": "ETB", "memo": name,
             "expires_at": int(time.time()) + 600}
    signed = _shop_key.sign(services.canonical_intent({"app_id": str(app.id), **order}), ec.ECDSA(hashes.SHA256()))
    intent = services.create_intent(app.id, **order, signature=b64u(cose.der_to_raw(signed)))
    return JsonResponse({"intent_id": str(intent.id), "item": name, "amount": price, "currency": "ETB"}, status=201)
