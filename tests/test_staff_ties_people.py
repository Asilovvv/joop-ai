"""Independent review of 11 Dec (PR #402), findings 2 and 3: a staff login could still be tied to a restaurant table,
a car-wash box, a tyre-service post or a quest room, and such a login was shut out of orders and requests. A login
tied before #402 in an event agency or a yurt camp stayed shut out, because every check read `staff_id` whatever
the niche. Now one rule (Pack.ties_logins) decides where a tie is offered and where it applies."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import PanelUser, Staff
from joop.niches import all_packs, get_pack
from joop.security import hash_password
from joop.web.app import create_app

from .test_review_fixes_31 import make
from .test_web import csrf_of

NOT_PEOPLE = {"restaurant": "Стол 1", "carwash": None, "tyres": None, "leisure": None}


def test_tables_boxes_posts_and_rooms_are_not_people():
    for name in NOT_PEOPLE:
        assert not get_pack(name).ties_logins, name
    for name in ("dental", "beauty", "lab", "fitness", "auto"):
        assert get_pack(name).ties_logins, name
    assert not any(p.ties_logins for p in all_packs().values() if p.has("stay") or not p.has("booking"))


def _first_row(niche):
    with db.new_session() as s:
        from joop.presets import create_business
        from .conftest import NOW_UTC
        b = create_business(s, slug=niche, name=niche, password=f"{niche}-pass-1", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        return s.exec(select(Staff).where(Staff.business_id == b.id).order_by(Staff.id)).first().id


@pytest.mark.parametrize("niche", sorted(NOT_PEOPLE))
def test_no_tie_is_offered_or_saved(settings, rt, engine, niche):
    row = _first_row(niche)
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": niche, "password": f"{niche}-pass-1", "csrf": csrf_of(c.get("/login").text)})
        page = c.get("/panel/accounts").text
        c.post("/panel/accounts", data={"name": "Айгуль", "login": "aigul", "password": "aigul-pass-1",
                                        "staff_id": str(row), "csrf": csrf_of(page)})  # a stale form still sends it
        token = c.post("/api/mobile/login", json={"company": niche, "password": f"{niche}-pass-1", "user": ""}).json()["token"]
        masters = c.get("/api/mobile/accounts", headers={"Authorization": f"Bearer {token}"}).json()["masters"]
    with db.new_session() as s:
        saved = s.exec(select(PanelUser)).one().staff_id
    assert "Привязать к сотруднику" not in page and masters is False and saved is None


def _old_tie(slug, niche, person):
    row = make(slug, niche, person) if person else _first_row(niche)
    with db.new_session() as s:
        business_id = s.get(Staff, row).business_id
        s.add(PanelUser(business_id=business_id, name="Азамат", login="azamat",
                        password_hash=hash_password("azamat-pass-1"), staff_id=row))
        s.commit()


@pytest.mark.parametrize("slug, niche, person, pages", [
    ("toi", "events", "Ведущий Азамат", ["/panel/leads"]),
    ("sonkul", "yurts", "Юрта на двоих", ["/panel/leads"]),
    ("restaurant", "restaurant", None, ["/panel/orders", "/panel/leads"]),
])
def test_a_tie_saved_before_the_rule_no_longer_shuts_the_login_out(settings, rt, engine, slug, niche, person, pages):
    _old_tie(slug, niche, person)
    with TestClient(create_app(settings, rt, init=False)) as c:
        r = c.post("/login", data={"slug": slug, "user": "azamat", "password": "azamat-pass-1",
                                   "csrf": csrf_of(c.get("/login").text)}, follow_redirects=False)
        assert r.status_code == 303
        assert all(c.get(p).status_code == 200 for p in pages)
        token = c.post("/api/mobile/login", json={"company": slug, "password": "azamat-pass-1", "user": "azamat"}).json()["token"]
        me = c.get("/api/mobile/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["role"] == "staff" and me.json()["sections"]["leads"]


def test_a_masters_login_in_a_salon_still_sees_only_her_own(settings, rt, engine):
    _old_tie("beauty", "beauty", None)
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "beauty", "user": "azamat", "password": "azamat-pass-1", "csrf": csrf_of(c.get("/login").text)})
        assert c.get("/panel/leads").status_code == 403
        token = c.post("/api/mobile/login", json={"company": "beauty", "password": "azamat-pass-1", "user": "azamat"}).json()["token"]
        me = c.get("/api/mobile/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["role"] == "master"


def test_a_tailors_master_login_has_no_jobs(settings, rt, engine):
    _old_tie("sewing", "sewing", None)
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = c.post("/api/mobile/login", json={"company": "sewing", "password": "azamat-pass-1", "user": "azamat"}).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        me = c.get("/api/mobile/me", headers=h).json()
        assert me["role"] == "master" and me["sections"]["jobs"] is False
        assert c.get("/api/mobile/jobs", headers=h).status_code == 403
