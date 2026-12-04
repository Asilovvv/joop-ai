"""Guessing from many addresses must not lock the owner out of their own panel (security review, finding F4)."""

import pytest
from fastapi.testclient import TestClient

from joop.web import app as web_app
from joop.web.app import _login_fails, create_app

KNOWN_COOKIE = "joop_known"

from .test_web import csrf_of


@pytest.fixture
def app(settings, rt, business):
    _login_fails.clear()
    yield create_app(settings, rt, init=False)
    _login_fails.clear()


def _guess_from_many_addresses(c, monkeypatch, times):
    """Each wrong guess comes from its own address, as from a botnet."""
    token = csrf_of(c.get("/login").text)
    for i in range(times):
        monkeypatch.setattr(web_app, "client_ip", lambda request, i=i: f"203.0.113.{i}")
        c.post("/login", data={"slug": "aktish", "password": "wrong", "csrf": token}, follow_redirects=False)
    monkeypatch.setattr(web_app, "client_ip", lambda request: "198.51.100.7")  # the owner's own address
    return token


def _owner_login(c, token):
    return c.post("/login", data={"slug": "aktish", "password": "secret-pass", "csrf": token}, follow_redirects=False)


def test_owner_on_a_known_browser_still_logs_in_after_guessing_elsewhere(app, monkeypatch):
    with TestClient(app) as c:
        token = csrf_of(c.get("/login").text)
        assert _owner_login(c, token).headers["location"] == "/panel"
        assert c.cookies.get(KNOWN_COOKIE)
        c.post("/logout", data={"csrf": csrf_of(c.get("/panel").text)})
        token = _guess_from_many_addresses(c, monkeypatch, web_app.LOGIN_MAX_FAILS_PER_NAME + 5)
        assert _owner_login(c, token).headers["location"] == "/panel"


def test_a_new_browser_is_still_capped_for_the_account(app, monkeypatch):
    """The cap for the account overall still stops guessing spread over many addresses."""
    with TestClient(app) as c:
        token = _guess_from_many_addresses(c, monkeypatch, web_app.LOGIN_MAX_FAILS_PER_NAME)
        assert _owner_login(c, token).headers["location"] == "/login"


def test_a_forged_known_cookie_does_not_lift_the_cap(app, monkeypatch):
    with TestClient(app) as c:
        token = _guess_from_many_addresses(c, monkeypatch, web_app.LOGIN_MAX_FAILS_PER_NAME)
        c.cookies.set(KNOWN_COOKIE, "WyJiMSJd.forged.signature")
        assert _owner_login(c, token).headers["location"] == "/login"


def test_a_known_browser_is_still_capped_from_its_own_address(app):
    """Remembered or not, one address gets 5 wrong passwords for an account."""
    with TestClient(app) as c:
        token = csrf_of(c.get("/login").text)
        assert _owner_login(c, token).headers["location"] == "/panel"
        c.post("/logout", data={"csrf": csrf_of(c.get("/panel").text)})
        token = csrf_of(c.get("/login").text)
        for _ in range(web_app.LOGIN_MAX_FAILS):
            c.post("/login", data={"slug": "aktish", "password": "wrong", "csrf": token}, follow_redirects=False)
        assert _owner_login(c, token).headers["location"] == "/login"


def _guess_in_the_app(c, monkeypatch, times):
    for i in range(times):
        monkeypatch.setattr(web_app, "client_ip", lambda request, i=i: f"203.0.113.{i}")
        c.post("/api/mobile/login", json={"company": "aktish", "password": "wrong"})
    monkeypatch.setattr(web_app, "client_ip", lambda request: "198.51.100.7")


def test_the_app_with_its_known_note_still_logs_in_after_guessing_elsewhere(app, monkeypatch):
    import joop.web.mobile as mobile
    monkeypatch.setattr(mobile, "client_ip", lambda request: web_app.client_ip(request))
    with TestClient(app) as c:
        first = c.post("/api/mobile/login", json={"company": "aktish", "password": "secret-pass"}).json()
        assert first["known"]
        _guess_in_the_app(c, monkeypatch, web_app.LOGIN_MAX_FAILS_PER_NAME + 5)
        assert c.post("/api/mobile/login", json={"company": "aktish", "password": "secret-pass"}).status_code == 429
        r = c.post("/api/mobile/login", json={"company": "aktish", "password": "secret-pass", "known": first["known"]})
        assert r.status_code == 200
        assert r.json()["known"]


def test_a_signup_in_the_app_makes_the_device_known(app, monkeypatch):
    with TestClient(app) as c:
        r = c.post("/api/mobile/signup", json={"name": "Новая клиника", "niche": "dental", "phone": "+996700112233",
                                              "password": "long-enough-pass"})
        assert r.status_code == 200, r.text
        slug, known = r.json()["business"]["slug"], r.json()["known"]
        for i in range(web_app.LOGIN_MAX_FAILS_PER_NAME):
            monkeypatch.setattr(web_app, "client_ip", lambda request, i=i: f"203.0.113.{i}")
            c.post("/api/mobile/login", json={"company": slug, "password": "wrong"})
        monkeypatch.setattr(web_app, "client_ip", lambda request: "198.51.100.7")
        login = {"company": slug, "password": "long-enough-pass"}
        assert c.post("/api/mobile/login", json=login).status_code == 429
        assert c.post("/api/mobile/login", json={**login, "known": known}).status_code == 200


def test_a_new_password_ends_what_the_known_note_allows(app, monkeypatch):
    """Independent review of 4 Dec: someone who once had the password kept the lifted cap after it was changed."""
    with TestClient(app) as c:
        token = csrf_of(c.get("/login").text)
        assert _owner_login(c, token).headers["location"] == "/panel"
        app_note = c.post("/api/mobile/login", json={"company": "aktish", "password": "secret-pass"}).json()["known"]
        r = c.post("/panel/settings/password", data={"current": "secret-pass", "new": "brand-new-pass-1",
                                                     "csrf": csrf_of(c.get("/panel/settings").text)}, follow_redirects=False)
        assert r.status_code in (302, 303)
        c.post("/logout", data={"csrf": csrf_of(c.get("/login").text)})
        token = _guess_from_many_addresses(c, monkeypatch, web_app.LOGIN_MAX_FAILS_PER_NAME)
        r = c.post("/login", data={"slug": "aktish", "password": "brand-new-pass-1", "csrf": token}, follow_redirects=False)
        assert r.headers["location"] == "/login"  # the old browser note no longer lifts the cap
        r = c.post("/api/mobile/login", json={"company": "aktish", "password": "brand-new-pass-1", "known": app_note})
        assert r.status_code == 429  # nor the old app note


def test_signing_up_on_the_site_makes_the_browser_known(settings, rt, engine):
    import dataclasses
    _login_fails.clear()
    with TestClient(create_app(dataclasses.replace(settings, signup_enabled=True), rt, init=False)) as c:
        token = csrf_of(c.get("/signup").text)
        c.post("/signup", data={"name": "Салон Гүл", "niche": "beauty", "contact_name": "Айгуль", "phone": "0555 111 222",
                                "password": "long-password", "csrf": token}, follow_redirects=False)
        assert c.cookies.get(KNOWN_COOKIE)
    _login_fails.clear()
