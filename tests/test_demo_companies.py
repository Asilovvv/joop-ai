"""DEMO_COMPANIES: a demo server that starts on an empty database makes its example companies itself.

A free PaaS instance (render.yaml) loses its database on every restart, so the founder console opened empty and there
was nothing to show: no companies by sphere, no panel to open, no customer page."""

import dataclasses
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import billing, db, demo_companies, founder_calls
from joop import signup as signup_module
from joop.config import settings_from_env
from joop.models import Business, Service, Slot, Subscription
from joop.security import verify_password
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_saas import csrf_of, owner_login, saas_settings  # noqa: F401  (fixtures)

LIST = "restaurant, restaurant, dental, no-such-sphere, hotel"
PASSWORD = "show-pass-12345"


def demo_settings(saas_settings, companies=LIST, password=PASSWORD):  # noqa: F811
    return dataclasses.replace(saas_settings, demo_companies=companies, demo_password=password)


def companies(s) -> list[Business]:
    return list(s.exec(select(Business).order_by(Business.id)).all())


def test_a_demo_server_with_an_empty_database_makes_the_listed_companies(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    rt.settings = settings
    with TestClient(create_app(settings, rt)) as c:  # the server starts: no command, nobody signs anything up
        with db.new_session() as s:
            made = companies(s)
            # a sphere named twice gives two companies; a key that is not a sphere is skipped
            assert [(b.slug, b.name, b.niche) for b in made] == [
                ("demo-restaurant", "Демо Кафе Ала-Тоо", "restaurant"),
                ("demo-restaurant-2", "Демо Кафе Ала-Тоо 2", "restaurant"),
                ("demo-dental", "Демо Ак-Тиш Дент", "dental"),  # every example says it is one
                ("demo-hotel", "Демо Гостевой Дом", "hotel"),
            ]
            for b in made:
                sub = billing.get_subscription(s, b.id)
                assert (sub.status, sub.source) == ("trial", demo_companies.SOURCE)
                assert billing.state(sub, NOW_UTC).days_left == settings.trial_days
                assert b.example_ok and b.menu_enabled  # customers are shown its price list, on the page too
                assert verify_password(PASSWORD, b.admin_password_hash)
                assert s.exec(select(Service.id).where(Service.business_id == b.id)).first() is not None
            dental = made[2]
            assert dental.page_booking  # where people book a time, they book it on the page
            assert s.exec(select(Slot.id).where(Slot.business_id == dental.id)).first() is not None
            assert (dental.address, dental.phone) == ("", "")  # the example's fictional contacts are not kept
        # the owner's side: the panel opens with the company's login and the demo password
        token = csrf_of(c.get("/login").text)
        r = c.post("/login", data={"slug": "demo-restaurant", "password": PASSWORD, "csrf": token}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/panel")
        # the app: the same login
        app = c.post("/api/mobile/login", json={"company": "demo-dental", "user": "", "password": PASSWORD, "known": ""})
        assert app.status_code == 200 and app.json()["token"]
        c.cookies.clear()
        # the customer's side: the price list and the chat
        page = c.get("/m/demo-restaurant").text
        assert "Демо Кафе Ала-Тоо" in page and "Плов" in page and "350" in page
        assert c.get("/c/demo-restaurant").status_code == 200


def test_a_restart_makes_nothing_twice_and_a_server_with_companies_is_left_alone(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    with db.new_session() as s:
        assert len(demo_companies.seed(s, settings, NOW_UTC)) == 4
    with db.new_session() as s:
        assert demo_companies.seed(s, settings, NOW_UTC) == []  # the next start
        assert len(companies(s)) == 4


def test_a_server_with_a_real_company_gets_no_examples(saas_settings, rt, engine, business):  # noqa: F811
    with db.new_session() as s:
        assert demo_companies.seed(s, demo_settings(saas_settings), NOW_UTC) == []
        assert [b.slug for b in companies(s)] == ["aktish"]


def test_without_the_setting_a_server_makes_no_examples(saas_settings, rt, engine):  # noqa: F811
    rt.settings = saas_settings
    with TestClient(create_app(saas_settings, rt)):
        with db.new_session() as s:
            assert companies(s) == []
    with db.new_session() as s:
        assert demo_companies.seed(s, demo_settings(saas_settings, companies=" , "), NOW_UTC) == []
        assert demo_companies.seed(s, demo_settings(saas_settings, companies="no-such-sphere"), NOW_UTC) == []


@pytest.mark.parametrize("weak", ["", "short"])  # a password shorter than a sign-up accepts is not used either
def test_without_a_demo_password_nobody_can_guess_an_example_s_login(saas_settings, rt, engine, weak):  # noqa: F811
    with db.new_session() as s:
        made = demo_companies.seed(s, demo_settings(saas_settings, companies="dental, hotel", password=weak), NOW_UTC)
        hashes = [b.admin_password_hash for b in made]
        assert len(set(hashes)) == 2 and all(hashes)
        assert not any(verify_password(guess, h) for h in hashes for guess in ("", "short", "demo", "demo-dental"))


def test_the_list_is_bounded(saas_settings, rt, engine):  # noqa: F811
    assert len(demo_companies.wanted(", ".join(["dental"] * 100))) == demo_companies.MAX
    assert demo_companies.wanted("Dental; hotel\nrestaurant other_delivery") == ["dental", "hotel", "restaurant", "other_delivery"]


def test_the_founder_sees_which_companies_are_examples_and_is_not_told_to_call_them(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings, companies="dental, restaurant")
    rt.settings = settings
    with TestClient(create_app(settings, rt)) as c:
        with db.new_session() as s:
            real = signup_module.register(s, slug="dent-plus", name="Дент Плюс", niche="dental", phone="0555 123 457",
                                          password="long-password", trial_days=14, now=NOW_UTC, contact_name="Айбек")
            s.commit()
            real_id = real.id
        csrf_of(c.get("/owner/login").text)
        owner_login(c)
        home = c.get("/owner").text
        assert "Компании по сферам (3)" in home
        assert home.count('<span class="chip">пример</span>') == 2
        row = home[home.index("<b>Дент Плюс</b>"):]
        assert "пример" not in row[:row.index("</td>")]
        assert "2 из них — примеры" in home and "DEMO_COMPANIES" in home
    with db.new_session() as s:
        # two days later a company that signed up and stopped halfway is worth a call; an example has nobody to call
        found = founder_calls.calls(s, NOW_UTC + timedelta(days=2))
        assert [call.business_id for call in found] == [real_id]
        # and when the trial is about to end
        late = founder_calls.calls(s, NOW_UTC + timedelta(days=12))
        assert [call.business_id for call in late] == [real_id]


def test_a_console_without_examples_says_nothing_about_them(saas_settings, rt, engine, business):  # noqa: F811
    rt.settings = saas_settings
    with TestClient(create_app(saas_settings, rt, init=False)) as c:
        owner_login(c)
        home = c.get("/owner").text
        assert "пример" not in home and "DEMO_COMPANIES" not in home


def test_the_settings_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("DEMO_COMPANIES", " dental, hotel ")
    monkeypatch.setenv("DEMO_PASSWORD", " show-pass-12345 ")
    s = settings_from_env()
    assert (s.demo_companies, s.demo_password) == ("dental, hotel", "show-pass-12345")
    monkeypatch.delenv("DEMO_COMPANIES")
    monkeypatch.delenv("DEMO_PASSWORD")
    s = settings_from_env()
    assert (s.demo_companies, s.demo_password) == ("", "")


def test_a_failure_to_make_the_examples_does_not_stop_the_server(saas_settings, rt, engine, monkeypatch):  # noqa: F811
    def broken(*_args, **_kwargs):
        raise RuntimeError("no examples today")

    monkeypatch.setattr(demo_companies, "seed", broken)
    settings = demo_settings(saas_settings)
    rt.settings = settings
    with TestClient(create_app(settings, rt)) as c:
        assert c.get("/health").json() == {"ok": True}
