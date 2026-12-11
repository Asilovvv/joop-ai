"""Independent review of 9 Dec 2026 on #386-#397, finding 6: «Доступ сотрудников» offered to tie a login to a yurt
or an event host, and such a login landed on an empty «Записи» with no way to the requests it was for."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import PanelUser, Staff
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of


def make(slug, niche, person):
    with db.new_session() as s:
        b = create_business(s, slug=slug, name=slug, password=f"{slug}-pass-1", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        return s.exec(select(Staff).where(Staff.business_id == b.id, Staff.name == person)).one().id


def test_a_login_is_tied_to_a_person_only_where_customers_book_people(settings, rt, engine):
    people = {"toi": make("toi", "events", "Ведущий Азамат"), "sonkul": make("sonkul", "yurts", "Юрта на двоих"),
              "lab": make("lab", "lab", "Процедурный кабинет")}
    tied = {}
    with TestClient(create_app(settings, rt, init=False)) as c:
        for slug, person in people.items():
            c.cookies.clear()
            c.post("/login", data={"slug": slug, "password": f"{slug}-pass-1", "csrf": csrf_of(c.get("/login").text)})
            page = c.get("/panel/accounts").text
            c.post("/panel/accounts", data={"name": "Айгуль", "login": f"aigul-{slug}", "password": "aigul-pass-1",
                                            "staff_id": str(person), "csrf": csrf_of(page)})  # a stale form still sends it
            token = c.post("/api/mobile/login", json={"company": slug, "password": f"{slug}-pass-1", "user": ""}).json()["token"]
            masters = c.get("/api/mobile/accounts", headers={"Authorization": f"Bearer {token}"}).json()["masters"]
            tied[slug] = ("Привязать к сотруднику" in page, masters)
    with db.new_session() as s:
        saved = {u.login: u.staff_id for u in s.exec(select(PanelUser)).all()}
    assert tied == {"toi": (False, False), "sonkul": (False, False), "lab": (True, True)}
    assert saved == {"aigul-toi": None, "aigul-sonkul": None, "aigul-lab": people["lab"]}
