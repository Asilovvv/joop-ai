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
