"""Security review of 4 December 2026: login throttling, owner sessions and response headers."""

import pytest
from fastapi.testclient import TestClient

from joop import db
from joop.models import Business
from joop.web import app as web_app
from joop.web.app import _login_fails, create_app

from .test_web import csrf_of, login


@pytest.fixture
def app(settings, rt, business):
    _login_fails.clear()
    yield create_app(settings, rt, init=False)
    _login_fails.clear()


def _set_phone(bid, phone):
    with db.new_session() as s:
        b = s.get(Business, bid)
        b.phone = phone
        s.add(b)
        s.commit()


def test_spellings_of_one_phone_share_one_counter_in_the_app(app, business):
    """Before: «0555123456x», «0555123456xx»… each got a fresh counter; 300 guesses from one address passed."""
    _set_phone(business.id, "+996555123456")
    with TestClient(app) as c:
        codes = [c.post("/api/mobile/login", json={"company": "0555123456" + "x" * i, "password": "wrong"}).status_code
                 for i in range(1, 8)]
        assert codes == [401] * 5 + [429] * 2
        assert c.post("/api/mobile/login", json={"company": "+996 555 123 456", "password": "secret-pass"}).status_code == 429


def test_spellings_of_one_phone_share_one_counter_in_the_panel(app, business):
    _set_phone(business.id, "+996555123456")
    with TestClient(app) as c:
        token = csrf_of(c.get("/login").text)
        for i in range(6):
            c.post("/login", data={"slug": f"0555-123-456{'.' * i}", "password": "wrong", "csrf": token}, follow_redirects=False)
        assert "Слишком много неудачных попыток" in c.get("/login").text


def test_one_address_cannot_guess_through_many_names(app, business):
    with TestClient(app) as c:
        token = csrf_of(c.get("/login").text)
        for i in range(web_app.LOGIN_MAX_FAILS_PER_ADDRESS):
            c.post("/login", data={"slug": f"nobody-{i}", "password": "x", "csrf": token}, follow_redirects=False)
        r = c.post("/login", data={"slug": "ak-tish", "password": "secret-pass", "csrf": token}, follow_redirects=False)
        assert r.headers["location"] == "/login"  # refused before the password is even checked


def test_failed_login_counters_stay_bounded(app, business, monkeypatch):
    monkeypatch.setattr(web_app, "LOGIN_FAILS_KEPT", 50)
    monkeypatch.setattr(web_app, "LOGIN_MAX_FAILS_PER_ADDRESS", 10_000)
    with TestClient(app) as c:
        token = csrf_of(c.get("/login").text)
        for i in range(200):
            c.post("/login", data={"slug": f"nobody-{i}", "password": "x", "csrf": token}, follow_redirects=False)
    assert len(_login_fails) <= 50 + 3


def test_a_new_company_password_ends_every_other_owner_session(app, business):
    """Before: a copied owner cookie kept working for 14 days after the password was changed."""
    with TestClient(app) as victim, TestClient(app) as attacker:
        token = login(victim)
        login(attacker)
        r = victim.post("/panel/settings/password", data={"current": "secret-pass", "new": "brand-new-pass-1", "csrf": token},
                        follow_redirects=False)
        assert r.status_code == 303
        assert victim.get("/panel/settings", follow_redirects=False).status_code == 200  # the one who changed it stays
        assert attacker.get("/panel/settings", follow_redirects=False).status_code == 303  # every other session ends


def test_pages_refuse_to_be_framed_except_the_site_chat(app, business):
    with TestClient(app) as c:
        login(c)
        for path in ("/login", "/panel", "/panel/api", "/owner/login"):
            h = c.get(path, follow_redirects=False).headers
            assert h["x-frame-options"] == "SAMEORIGIN" and "frame-ancestors 'self'" in h["content-security-policy"]
            assert h["x-content-type-options"] == "nosniff"
        slug = business.slug
        h = c.get(f"/c/{slug}?embed=1").headers
        assert "x-frame-options" not in h  # the chat lives in an iframe on the business's own site


def test_https_servers_send_hsts(settings, rt, business):
    import dataclasses

    secure = dataclasses.replace(settings, secure_cookies=True)
    with TestClient(create_app(secure, rt, init=False), base_url="https://testserver") as c:
        assert "max-age=31536000" in c.get("/login").headers["strict-transport-security"]


def test_a_channel_id_alone_is_not_saved(app, business):
    """Security review 4.12: saving another business's Instagram or WhatsApp id with no token diverted its messages."""
    with TestClient(app) as c:
        token = login(c)
        for field in ("ig_account_id", "wa_phone_number_id"):
            r = c.post("/panel/channels", data={"csrf": token, field: "17841400000000001"})
            assert "только вместе с его токеном" in r.text
    with db.new_session() as s:
        b = s.get(Business, business.id)
        assert b.ig_account_id == "" and b.wa_phone_number_id == ""
