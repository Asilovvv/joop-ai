"""Where customers reserve a place that seats guests — a café table, a karaoke room, a bowling lane — the public page
and the booking page say «бронь», not «запись»: nobody «записывается» to a café. Found on the walk of a café's page:
«Записаться онлайн», «Запись онлайн», «Вы записаны», a list of dishes under «Услуга» in the table form, and a cart
whose button read «Записаться онлайн · 2 шт.»."""

import json
import re

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import Booking, Business
from joop.niches import all_packs, get_pack
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_booking_page import CLOCK, form_clock  # noqa: F401 - the form's clock

SIGN_UP = ("Записаться", "записаться", "Запись онлайн", "Вы записаны", "записывает", "для записи", "Записать")
SIGN_UP_KY = ("жазылуу", "Жазылуу", "жазылдыңыз", "жазат")


def company(niche: str, page_booking: bool = True) -> int:
    with db.new_session() as s:
        b = create_business(s, slug=f"place-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok, b.menu_enabled, b.page_booking = True, True, page_booking  # the owner kept the example as their own
        b.telegram_bot_token, b.admin_chat_ids = "123:TEST", "555"  # staff alerts go to a Telegram chat
        s.add(b)
        s.commit()
        return b.id


def visible(html: str) -> str:
    """What a customer reads: no scripts, styles or tags."""
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def book(c, slug: str, lang: str = "", party: str = "2") -> tuple[str, str, str, str]:
    """The customer's walk: the list of times, the form, the confirmation, the calendar file."""
    q = "&lang=ky" if lang else ""
    pick = c.get(f"/m/{slug}/book" + ("?lang=ky" if lang else "")).text
    slot_id = int(re.search(r'href="\?slot=(\d+)', pick).group(1))
    form = c.get(f"/m/{slug}/book?slot={slot_id}{q}").text
    fields = dict(re.findall(r'<input type="hidden" name="(slot|t|lang)" value="([^"]*)"', form))
    CLOCK["t"] += 5
    done = c.post(f"/m/{slug}/book", data={**fields, "name": "Айбек", "phone": "0555123456", "party": party}, follow_redirects=False)
    assert done.status_code == 303, done.text[:300]
    where = done.headers["location"]
    return pick, form, c.get(where).text, c.get(where.split("?")[0] + "/booking.ics").text


def test_only_places_that_seat_guests_are_reserved():
    places = sorted(n for n, p in all_packs().items() if p.books_places)
    assert places == ["leisure", "restaurant"]
    assert not get_pack("dental").books_places and not get_pack("hotel").books_places  # a room for nights is a stay


@pytest.mark.parametrize("niche", ["restaurant", "leisure"])
def test_a_place_is_reserved_on_its_pages_not_signed_up_for(niche, engine, settings, rt):
    company(niche)
    slug = f"place-{niche}"
    with TestClient(create_app(settings, rt, init=False)) as c:
        menu = c.get(f"/m/{slug}").text
        seen = visible(menu)
        assert "Забронировать онлайн" in seen and "Написать и забронировать · Чат на сайте" in seen
        assert "бронирует на свободное время" in seen
        pick, form, done, calendar = book(c, slug)
        assert "Бронь онлайн" in visible(pick)
        assert ">Забронировать</button>" in form and "Нажимая «Забронировать»" in visible(form)
        assert "<h1>Забронировано</h1>" in done and "Забронировать ещё" in done
        assert "SUMMARY:Бронь — Тест" in calendar
        for page in (menu, pick, form, done):
            for word in SIGN_UP:
                assert word not in visible(page), (niche, word)
    with db.new_session() as s:
        assert s.exec(select(Booking).where(Booking.source == "page")).one().party_size == 2
    [(_, note)] = rt.tg.sent  # staff read the same word in their alert
    assert note.startswith("Новая бронь со страницы: Айбек") and "гостей: 2" in note
    assert note.endswith("Клиент забронировал сам, без переписки.") and "запис" not in note.lower()


def test_a_cafe_table_is_booked_without_choosing_a_dish_and_its_cart_orders(engine, settings, rt):
    bid = company("restaurant")
    with TestClient(create_app(settings, rt, init=False)) as c:
        _, form, _, _ = book(c, "place-restaurant")
        assert 'name="service"' not in form and "Плов" not in form  # the menu is not a list of services to book
        assert 'name="party"' in form
        menu = c.get("/m/place-restaurant").text
        # the page's button books a table; once dishes are picked it sends the order, and says so
        assert re.search(r'<div class="bar"><a href="[^"]*/m/place-restaurant/book"[^>]*>Забронировать онлайн</a>', menu)
        # ... to where the café's orders go with or without booking on the page: here WhatsApp on its phone
        assert "label = " + json.dumps("Заказать") in menu and 'to = "https://wa.me/996555000002"' in menu
        # a dish posted by hand is not written into the booking either
        with db.new_session() as s:
            from joop.models import Service

            dish = s.exec(select(Service).where(Service.business_id == bid)).first()
        pick = c.get("/m/place-restaurant/book").text
        slot_id = int(re.search(r'href="\?slot=(\d+)', pick).group(1))
        fields = dict(re.findall(r'<input type="hidden" name="(slot|t|lang)" value="([^"]*)"',
                                 c.get(f"/m/place-restaurant/book?slot={slot_id}").text))
        CLOCK["t"] += 5
        r = c.post("/m/place-restaurant/book", data={**fields, "name": "Нурлан", "phone": "0555123457", "party": "2",
                                                      "service": str(dish.id)}, follow_redirects=False)
        assert r.status_code == 303
    with db.new_session() as s:
        assert [x.service for x in s.exec(select(Booking).where(Booking.business_id == bid).order_by(Booking.id)).all()] == ["", ""]


def test_a_karaoke_room_is_still_booked_for_a_listed_game(engine, settings, rt):
    company("leisure")
    with TestClient(create_app(settings, rt, init=False)) as c:
        _, form, _, _ = book(c, "place-leisure")
        assert 'name="service"' in form and "Боулинг" in form


def test_without_booking_on_the_page_a_cafe_s_button_orders(engine, settings, rt):
    company("restaurant", page_booking=False)
    with TestClient(create_app(settings, rt, init=False)) as c:
        menu = c.get("/m/place-restaurant").text
        assert re.search(r'<div class="bar"><a href="[^"]*"[^>]*>Заказать</a>', menu)
        seen = visible(menu)
        assert "Написать и забронировать · Чат на сайте" in seen and "бронирует на свободное время" in seen
        for word in SIGN_UP:
            assert word not in seen, word


def test_the_pages_of_a_place_in_kyrgyz(engine, settings, rt):
    company("restaurant")
    with TestClient(create_app(settings, rt, init=False)) as c:
        menu = visible(c.get("/m/place-restaurant?lang=ky").text)
        assert "Онлайн брондоо" in menu and "Жазып, брондоо" in menu
        pick, form, done, _ = book(c, "place-restaurant", lang="ky")
        assert "Онлайн брондоо" in visible(pick) and ">Брондоо</button>" in form and "<h1>Брондолду</h1>" in done
        for page in (menu, visible(pick), visible(form), visible(done)):
            for word in SIGN_UP_KY:
                assert word not in page, word


def test_where_people_book_a_person_s_time_the_pages_still_sign_up(engine, settings, rt):
    company("dental")
    with TestClient(create_app(settings, rt, init=False)) as c:
        menu = visible(c.get("/m/place-dental").text)
        assert "Записаться онлайн" in menu and "Написать и записаться" in menu and "записывает в свободное окно" in menu
        pick, form, done, calendar = book(c, "place-dental", party="1")
        assert "Запись онлайн" in visible(pick) and ">Записаться</button>" in form and "<h1>Вы записаны</h1>" in done
        assert 'name="service"' in form and "SUMMARY:Запись — Тест" in calendar
    [(_, note)] = rt.tg.sent
    assert note.startswith("Новая запись со страницы: Айбек") and note.endswith("Клиент записался сам, без переписки.")


def test_a_refused_table_form_speaks_of_a_reservation(engine, settings, rt):
    from joop import page_booking as pb

    company("restaurant")
    with TestClient(create_app(settings, rt, init=False)) as c:
        for _ in range(pb.PER_PHONE_AHEAD):
            book(c, "place-restaurant")
        pick = c.get("/m/place-restaurant/book").text
        slot_id = int(re.search(r'href="\?slot=(\d+)', pick).group(1))
        fields = dict(re.findall(r'<input type="hidden" name="(slot|t|lang)" value="([^"]*)"',
                                 c.get(f"/m/place-restaurant/book?slot={slot_id}").text))
        CLOCK["t"] += 5
        refused = c.post("/m/place-restaurant/book", data={**fields, "name": "Айбек", "phone": "0555123456", "party": "2"})
        seen = visible(refused.text)
        assert refused.status_code == 429 and f"уже есть {pb.PER_PHONE_AHEAD} брони вперёд" in seen
        for word in SIGN_UP:
            assert word not in seen, word
