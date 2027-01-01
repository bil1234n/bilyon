"""The start page and the browser version of the app: there to try things out, never in production."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.core.management import call_command
from django.test import Client

from apps.core import webapp


@pytest.fixture
def on(monkeypatch: Any, tmp_path: Any) -> None:
    monkeypatch.setitem(settings.BILYON, "WEB_APP", True)
    (tmp_path / "fonts").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Bilyon</title>")
    (tmp_path / "app.js").write_text("1")
    monkeypatch.setattr(webapp, "FOLDER", tmp_path)


@pytest.mark.django_db
def test_off_in_production() -> None:
    c = Client()
    assert c.get("/").url == "/dashboard/"
    for path in ("/app/", "/app/app.js", "/app/duo", "/try/checkout"):
        assert c.get(path).status_code == 404
    assert c.post("/try/order", {"item": "buna"}, content_type="application/json").status_code == 404


@pytest.mark.django_db
def test_serves_only_its_own_folder(on: None, tmp_path: Any) -> None:
    (tmp_path.parent / "secret.txt").write_text("no")
    c = Client()
    r = c.get("/app/")
    assert r.status_code == 200 and "frame-ancestors 'self'" in r["Content-Security-Policy"] and "X-Frame-Options" not in r
    assert c.get("/app/app.js")["Content-Type"].startswith("text/javascript")
    for path in ("/app/../secret.txt", "/app/%2e%2e/secret.txt", "/app/fonts", "/app//etc/passwd", "/app/nope.js"):
        assert c.get(path).status_code in (301, 404)


@pytest.mark.django_db
def test_the_start_page_and_a_fresh_checkout(on: None) -> None:
    c = Client()
    assert b"Bilyon is running" in c.get("/").content and b"0911 000 101" not in c.get("/").content
    assert c.get("/try/checkout").status_code == 404
    call_command("bilyon_demo")
    assert b"0911 000 101" in c.get("/").content
    page = c.get(c.get("/try/checkout").url)
    assert page.status_code == 200 and b"Two bags of Yirgacheffe" in page.content


# --- running it for real ------------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_health_checks_answer_by_ip_and_over_http(settings: Any) -> None:
    settings.SECURE_SSL_REDIRECT, settings.ALLOWED_HOSTS = True, ["pay.example.et"]
    c = Client(headers={"host": "10.1.2.3:8000"})
    assert c.get("/healthz").json() == {"status": "ok"} and c.get("/readyz").status_code == 200
    assert Client(headers={"host": "pay.example.et"}).get("/dashboard/login").status_code == 301


def test_every_setting_is_in_the_example_file() -> None:
    root = Path(settings.BASE_DIR)
    example = root.parent / ".env.example"
    if not example.exists():
        pytest.skip("running without the repository around it")
    code = "".join(p.read_text(encoding="utf-8") for d in ("config/settings", "apps") for p in (root / d).rglob("*.py"))
    used = set(re.findall(r'env_(?:str|int|bool|list|float)\(\s*"([A-Z0-9_]+)"', code))
    assert len(used) > 100
    text = example.read_text(encoding="utf-8")
    assert not sorted(n for n in used if not re.search(rf"\b{n}\b", text))


@pytest.mark.django_db
def test_ordering_in_the_demo_mini_app(on: None, client: Any, bob: Any) -> None:
    from tests.conftest import balance, confirmed, fund, register_user

    shop = register_user(client, "kaldis")
    fund(client, bob, "ETB", 10_000)
    browser = Client()
    for bad in ("{}", "[]", "nonsense", '{"item": "gold"}'):
        assert browser.post("/try/order", bad, content_type="application/json").status_code == 404
    first = browser.post("/try/order", {"item": "macchiato"}, content_type="application/json").json()
    second = browser.post("/try/order", {"item": "macchiato"}, content_type="application/json").json()
    assert first["intent_id"] != second["intent_id"] and first["amount"] == 3_500
    seen = client.get(f"/v1/miniapps/intents/{first['intent_id']}", headers=bob.h).json()
    assert (seen["app_name"], seen["memo"], seen["amount"]) == ("Kaldi's Coffee", "Macchiato", 3_500)
    paid = confirmed(client, bob, f"/v1/miniapps/intents/{first['intent_id']}/approve", None)
    assert paid.status_code == 200 and paid.json()["status"] == "APPROVED", paid.text
    assert balance(client, shop, "ETB") == 3_500 and balance(client, bob, "ETB") == 6_500
    mine = client.get("/v1/transactions", headers=bob.h).json()["items"][0]
    assert mine["counterparty"]["display_name"] == "Kaldi's Coffee" and mine["meta"]["memo"] == "Macchiato"
    assert client.get("/v1/transactions", headers=shop.h).json()["items"][0]["counterparty"]["handle"] == "bob"
