"""Нерабочие дни: holidays and a vacation besides the weekly days off (weekly review of 4 Dec 2026: Podium 26.10 lets
a business set temporary greetings for holidays; here the closed dates also take the times off booking).

The frozen clock is Wednesday 4 Nov 2026, 23:14 in Bishkek."""

from datetime import date, datetime, time

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import Business, Slot
from joop.slots import generate_slots
from joop.timeutil import is_off_hours, read_closed_dates, show_closed_dates
from joop.web.app import create_app

from .conftest import first_free_slot
from .test_mobile import auth, book, sign_in
from .test_web import client, login  # noqa: F401 - the client fixture

TODAY = date(2026, 11, 4)


def test_what_an_owner_types():
    days, problem = read_closed_dates("31.12–02.01, 08.03", TODAY)
    assert problem == ""
    assert days == [date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 2), date(2027, 3, 8)]
    assert read_closed_dates("31.12.2026-02.01.2027", TODAY)[0] == days[:3]
    assert read_closed_dates("01.11", TODAY)[0] == [date(2027, 11, 1)]  # a date already past this year: the next one
    assert read_closed_dates("", TODAY) == ([], "")
    assert read_closed_dates("завтра", TODAY)[1].startswith("Не понял")
    assert read_closed_dates("31.02", TODAY)[1].startswith("Не понял")
    assert "60" in read_closed_dates("01.12–28.02", TODAY)[1]
    assert show_closed_dates("2026-12-31,2027-01-01,2027-01-02,2027-03-08,2026-10-01", TODAY) == \
        "31.12.2026–02.01.2027, 08.03.2027"  # a past date is not shown again


def test_a_closed_date_is_off_hours():
    noon = datetime(2026, 12, 31, 12, 0)
    assert not is_off_hours(noon, "09:00", "19:00", "7")
    assert is_off_hours(noon, "09:00", "19:00", "7", "2026-12-31")


def _slots_on(business_id: int, day: date) -> list[Slot]:
    with db.new_session() as s:
        return [x for x in s.exec(select(Slot).where(Slot.business_id == business_id)).all() if x.start.date() == day]


def _save(client, closed: str):
    token = login(client)
    return client.post("/panel/settings", data={
        "csrf": token, "name": "Ак-Тиш Дент", "work_start": "09:00", "work_end": "19:00", "off7": "1",
        "timezone": "Asia/Bishkek", "closed_dates": closed})


def test_the_panel_closes_a_day_and_names_its_bookings(client, business):
    slot = first_free_slot(business.id)
    day = slot.start.date()
    book(business.id, slot)
    assert len(_slots_on(business.id, day)) > 1
    page = _save(client, f"{day:%d.%m}").text
    assert "уже есть 1 запись" in page
    left = _slots_on(business.id, day)
    assert [x.id for x in left] == [slot.id]  # the booked time stays, every free one is gone
    with db.new_session() as s:
        assert s.get(Business, business.id).closed_dates == day.isoformat()
    assert f'value="{day:%d.%m.%Y}"' in client.get("/panel/settings").text


def test_a_typo_saves_nothing(client, business):
    page = _save(client, "31.12 по 02.01").text
    assert "Нерабочие дни не сохранены" in page
    with db.new_session() as s:
        assert s.get(Business, business.id).closed_dates == ""


def test_opening_times_skips_closed_dates(business):
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.closed_dates = "2027-01-01"
        staff_id = first_free_slot(b.id).staff_id
        generate_slots(s, b, staff_id, date(2026, 12, 30), date(2027, 1, 2), time(9), time(12))
        s.commit()
    assert _slots_on(business.id, date(2027, 1, 1)) == []
    assert _slots_on(business.id, date(2026, 12, 31))


def test_the_app_reads_and_saves_them(settings, rt, business):
    with TestClient(create_app(settings, rt, init=False)) as c:
        headers = auth(sign_in(c).json()["token"])
        r = c.post("/api/mobile/contacts", headers=headers, json={"closed_dates": "31.12–02.01"})
        assert r.status_code == 200, r.text
        assert r.json()["closed_dates"] == "31.12.2026–02.01.2027" and r.json()["booked_on_closed"] == 0
        assert c.get("/api/mobile/contacts", headers=headers).json()["closed_dates"] == "31.12.2026–02.01.2027"
        bad = c.post("/api/mobile/contacts", headers=headers, json={"closed_dates": "Новый год"})
        assert bad.status_code == 422
