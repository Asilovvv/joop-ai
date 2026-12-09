"""Days a business closed (holidays, a vacation, the off-season) hold for stays too: a hotel, a yurt camp, a car hire
and a banquet hall get no AI booking on them, by code; and the holiday hint says what closing does in each niche."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, holidays, stays, timeutil
from joop.models import Business, Staff
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC, FakeLLM
from .test_stays import TODAY, hotel, say, stay
from .test_web import csrf_of


def _close(business_id: int, *days) -> None:
    with db.new_session() as s:
        b = s.get(Business, business_id)
        b.closed_dates = ",".join(d.isoformat() for d in days)
        s.add(b)
        s.commit()


def test_the_ai_books_no_night_on_a_closed_day(engine):
    b, rooms = hotel()
    cottage = rooms["Коттедж"].id
    closed = TODAY + timedelta(days=11)
    _close(b.id, closed)
    out = say(b.id, "Коттедж на 3 ночи, Алмаз, 0555 667 788", FakeLLM([stay(cottage, days_from=10, nights=3)]), "c1")
    assert out.stay_id is None
    assert f"{closed:%d.%m.%Y} мы не работаем. Подскажите, пожалуйста, другие даты." in out.reply
    out = say(b.id, "Тогда после, Алмаз, 0555 667 788", FakeLLM([stay(cottage, days_from=12, nights=2)]), "c2", chat="h2")
    assert out.stay_id  # from the next day on it books as before
    with db.new_session() as s:
        # a guest who phoned: the owner books the closed day herself if she wants to (closing is about the AI)
        made, why = stays.book_by_staff(s, s.get(Business, b.id), rooms["Стандартный номер"].id, closed,
                                        closed + timedelta(days=1), 1, "Айдай", "+996700111222", TODAY, NOW_UTC)
        assert made is not None and why == ""


def test_a_banquet_hall_takes_no_event_on_a_closed_date(engine):
    with db.new_session() as s:
        b = create_business(s, slug="toikana", name="Тойкана", password="hall-pass-1", niche="banquet", demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        room = s.exec(select(Staff).where(Staff.business_id == b.id)).first()
        bid, room_id = b.id, room.id
    when = TODAY + timedelta(days=20)
    _close(bid, when)
    reply = FakeLLM([stay(room_id, days_from=20, nights=1, guests=50)])
    out = say(bid, "Зал на 50 гостей, Алмаз, 0555 667 788", reply, "b1", chat="b1")
    assert out.stay_id is None and f"{when:%d.%m.%Y} мы не работаем. Подскажите, пожалуйста, другую дату." in out.reply


def test_the_holiday_hint_says_what_closing_does_in_each_niche(engine, settings, rt, monkeypatch):
    assert holidays.close_effect("dental") == "ИИ не предложит на них запись"
    assert holidays.close_effect("hotel") == "ИИ не забронирует эти даты"
    assert holidays.close_effect("restaurant") == "ИИ не предложит на них запись"  # tables are booked for a time
    assert holidays.close_effect("water") == "ИИ скажет клиентам, что вы не работаете"
    with db.new_session() as s:
        water = create_business(s, slug="voda", name="Вода", password="water-pass-1", niche="water", demo=True, now_utc=NOW_UTC)
        water.example_ok = True  # its hours are its own: the hint is for real hours, not the example's
        s.commit()
    hotel()
    monkeypatch.setattr(timeutil, "clock", lambda: datetime(2026, 12, 20, 6, 0, tzinfo=timezone.utc))  # 11 days before
    with TestClient(create_app(settings, rt, init=False)) as c:
        for slug, password, said in (("hotel", "hotel-pass", "ИИ не забронирует эти даты, а клиентам скажет"),
                                     ("voda", "water-pass-1", "закройте их: ИИ скажет клиентам, что вы не работаете.")):
            c.post("/login", data={"slug": slug, "password": password, "csrf": csrf_of(c.get("/login").text)})
            page = c.get("/panel").text
            assert 'id="holiday"' in page, slug
            assert said in page and "ИИ не предложит запись" not in page, slug
            c.post("/logout", data={"csrf": csrf_of(page)})
