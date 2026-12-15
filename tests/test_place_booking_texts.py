"""After a table or a karaoke room is reserved on the page, what the customer is told later says «бронь» too.

Found by the independent review of 15 Dec (#425): the page said «Забронировано… подтвердите бронь», then the bot
answered the «Напомнить в Telegram» tap with «Ваша запись в «…»… Стол 1», and the reminder the day before said «вы
записаны… Специалист: Стол 1». A karaoke room too small for the party was called a «стол»."""

import re
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import confirm, db, reschedule
from joop.agent.engine import handle_incoming
from joop.channels.base import IncomingMessage
from joop.models import Booking, Business, Slot, Staff
from joop.scheduler import reminder_text
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_booking_page import CLOCK, form_clock  # noqa: F401 - the form's clock
from .test_place_pages import company, visible

SIGN_UP = ("запис", "Запис", "Специалист")
SIGN_UP_KY = ("жазыл", "Жазыл", "Адис")
WHEN = datetime(2026, 11, 6, 12, 0)


def business_of(niche: str) -> Business:
    with db.new_session() as s:
        return s.exec(select(Business).where(Business.slug == f"place-{niche}")).one()


def booking_of(niche: str, staff_name: str, service: str = "") -> Booking:
    return Booking(business_id=business_of(niche).id, customer_name="Айбек", customer_phone="+996555123456", start=WHEN,
                   staff_name=staff_name, service=service, status="booked", party_size=2)


@pytest.mark.parametrize("niche,staff,service", [("restaurant", "Стол 1", ""), ("leisure", "Дорожка 1", "Боулинг, 1 час")])
def test_the_reminder_of_a_reserved_place_speaks_of_a_reservation(niche, staff, service, engine):
    company(niche)
    b = business_of(niche)
    text = reminder_text(b, booking_of(niche, staff, service))
    assert text.startswith(f"Напоминаем: завтра, Пт 06.11 12:00, у вас бронь в «Тест»{f' ({service})' if service else ''}: {staff}.")
    assert text.endswith(confirm.ASK_RU)
    ky = reminder_text(b, booking_of(niche, staff, service), kyrgyz=True)
    assert "брондооңуз бар" in ky and staff in ky and ky.endswith(confirm.ASK_KY)
    for word in SIGN_UP:
        assert word not in text, word
    for word in SIGN_UP_KY:
        assert word not in ky, word


def test_the_reminder_of_a_visit_to_a_person_is_as_it_was(engine):
    company("dental")
    b = business_of("dental")
    text = reminder_text(b, booking_of("dental", "Айгуль Сатарова", "Чистка"))
    assert text.startswith("Напоминаем: завтра, Пт 06.11 12:00, вы записаны в «Тест» (Чистка). Специалист: Айгуль Сатарова.")
    assert "жазылгансыз" in reminder_text(b, booking_of("dental", "Айгуль Сатарова"), kyrgyz=True)


@pytest.mark.parametrize("lang,expected,gone", [("", "Ваша бронь в «Тест»:", SIGN_UP), ("ky", "брондооңуз:", SIGN_UP_KY)])
def test_the_bot_s_answer_to_the_reminder_tap_speaks_of_a_reservation(lang, expected, gone, engine, settings, rt):
    bid = company("restaurant")
    with db.new_session() as s:
        b = s.get(Business, bid)
        b.telegram_bot_username = "cafe_bot"
        s.add(b)
        first = s.exec(select(Slot).where(Slot.business_id == bid, Slot.status == "free").order_by(Slot.start)).first().start.date()
        slot_id = s.exec(select(Slot.id).where(Slot.business_id == bid, Slot.status == "free",
                                               Slot.start >= datetime.combine(first + timedelta(days=1), datetime.min.time()))
                         .order_by(Slot.start)).first()  # not today's: a reminder comes the day before
        s.commit()
    q = "&lang=ky" if lang else ""
    with TestClient(create_app(settings, rt, init=False)) as c:
        form = c.get(f"/m/place-restaurant/book?slot={slot_id}{q}").text
        fields = dict(re.findall(r'<input type="hidden" name="(slot|t|lang)" value="([^"]*)"', form))
        CLOCK["t"] += 5
        r = c.post("/m/place-restaurant/book", data={**fields, "name": "Айбек", "phone": "0555123456", "party": "2"}, follow_redirects=False)
        done = c.get(r.headers["location"]).text
    link = re.search(r"start=(b\d+_[0-9a-f]+(?:_ky)?)", done).group(1)
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, bid), IncomingMessage("telegram", "777", "command", f"/start {link}", "A", "r1"),
                              lambda: None, NOW_UTC)
    assert expected in out.reply and "Стол" in out.reply
    for word in gone:
        assert word not in out.reply, word


def test_a_released_or_moved_reservation_is_called_one(engine):
    company("restaurant")
    company("dental")
    cafe, dental = business_of("restaurant"), business_of("dental")
    row = booking_of("restaurant", "Стол 1")
    assert confirm.release_text(cafe, row, kyrgyz=False) == (
        "Вы не подтвердили бронь на Пт 06.11 12:00, поэтому она снята. Если хотите, забронирую снова — напишите удобное время.")
    assert "брондоону ырастаган жоксуз" in confirm.release_text(cafe, row, kyrgyz=True)
    assert confirm.release_text(dental, row, kyrgyz=False) == (
        "Вы не подтвердили запись на Пт 06.11 12:00, поэтому время освобождено. Если хотите, запишу снова — напишите удобное время.")
    table, doctor = Staff(business_id=cafe.id, name="Стол 2"), Staff(business_id=dental.id, name="Айгуль Сатарова")
    slot = Slot(business_id=cafe.id, staff_id=1, start=WHEN)
    assert reschedule.moved_text(cafe, slot, table, kyrgyz=False) == "Ваша бронь перенесена на Пт 06.11 12:00 (Стол 2). Если неудобно — напишите сюда."
    assert reschedule.moved_text(cafe, slot, table, kyrgyz=True).startswith("Брондооңуз ")
    assert reschedule.moved_text(dental, slot, doctor, kyrgyz=False) == (
        "Ваша запись перенесена на Пт 06.11 12:00 (Айгуль Сатарова). Если неудобно — напишите сюда.")
    assert reschedule.moved_text(dental, slot, doctor, kyrgyz=True).startswith("Жазылууңуз ")


@pytest.mark.parametrize("lang,gone", [("", ("стол", "Стол")), ("ky", ("үстөл", "Үстөл"))])
def test_a_room_too_small_for_the_party_is_not_called_a_table(lang, gone, engine, settings, rt):
    company("leisure")
    q = "?lang=ky" if lang else ""
    with TestClient(create_app(settings, rt, init=False)) as c:
        pick = c.get("/m/place-leisure/book" + q).text
        slot_id = int(re.search(r'href="\?slot=(\d+)', pick).group(1))
        form = c.get(f"/m/place-leisure/book?slot={slot_id}" + q.replace("?", "&")).text
        fields = dict(re.findall(r'<input type="hidden" name="(slot|t|lang)" value="([^"]*)"', form))
        CLOCK["t"] += 5
        r = c.post("/m/place-leisure/book", data={**fields, "name": "Айбек", "phone": "0555123456", "party": "19"})
        assert r.status_code == 422
        error = re.search(r'<p class="note err"[^>]*>(.*?)</p>', r.text, re.S).group(1)
        assert ("меньше мест" in error) if not lang else ("орун аз" in error)
        for word in gone:
            assert word not in error, word
    company("restaurant")  # a café's table is still a table
    with TestClient(create_app(settings, rt, init=False)) as c:
        pick = c.get("/m/place-restaurant/book").text
        slot_id = int(re.search(r'href="\?slot=(\d+)', pick).group(1))
        fields = dict(re.findall(r'<input type="hidden" name="(slot|t|lang)" value="([^"]*)"',
                                 c.get(f"/m/place-restaurant/book?slot={slot_id}").text))
        CLOCK["t"] += 5
        r = c.post("/m/place-restaurant/book", data={**fields, "name": "Айбек", "phone": "0555123456", "party": "19"})
        assert "За этим столом меньше мест" in visible(r.text)
