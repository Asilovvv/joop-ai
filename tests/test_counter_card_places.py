"""Printed cards and the upsell section in a place's words; honest notes where the page cannot book (review of 16 Dec).

A karaoke's counter card said «Запись 24/7 — …и запишем на свободное время», and with its own page's QR «Запишитесь
сами» under «Запись онлайн», though the page it opens says «Бронь онлайн». A hotel or a salon on Altegio that opened
/panel/card?via=book (a typed or old link) was told to turn on «Клиенты записываются сами», a switch it does not have.
The upsell section of the price list spoke of «запись» for a café and a karaoke too."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import Business
from joop.web.app import create_app

from .test_place_pages import company
from .test_web import csrf_of


def _panel(c, slug: str, password: str = "pass-12345"):
    c.cookies.clear()
    c.post("/login", data={"slug": slug, "password": password, "csrf": csrf_of(c.get("/login").text)})


def test_a_karaoke_prints_a_reservation(engine, settings, rt):
    company("leisure")
    with TestClient(create_app(settings, rt, init=False)) as c:
        _panel(c, "place-leisure")
        card = c.get("/panel/card").text
        assert "Бронь 24/7 — напишите нам" in card and "Брондоо 24/7" in card and "Запись 24/7" not in card
        own = c.get("/panel/card?via=book").text
        assert "Забронируйте сами — 24/7" in own and "Өзүңүз брондоңуз — 24/7" in own and "забронируйте за минуту" in own
        assert "Бронь онлайн" in own and "Запись онлайн" not in own and "Запишитесь сами" not in own
        sheet = c.get("/panel/cards?via=book").text
        assert "Забронируйте сами — 24/7" in sheet and "Запишитесь сами" not in sheet
        services = c.get("/panel/services").text
        assert "Что предложить к брони" in services and "добавляется к брони" in services and "к записи" not in services


def test_a_sphere_or_a_salon_that_cannot_book_on_the_page_is_told_why(engine, settings, rt):
    company("hotel")
    company("beauty")
    with db.new_session() as s:
        salon = s.exec(select(Business).where(Business.slug == "place-beauty")).one()
        salon.altegio_location_id = "12345"
        s.add(salon)
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        _panel(c, "place-hotel")
        hotel = c.get("/panel/card?via=book").text
        assert "В вашей сфере клиенты не выбирают время на странице — код ведёт в чат." in hotel
        assert "Клиенты записываются сами" not in hotel
        _panel(c, "place-beauty")
        salon_card = c.get("/panel/card?via=book").text
        assert "Ваш график ведётся в Altegio" in salon_card and "Клиенты записываются сами" not in salon_card


def test_a_salon_still_prints_its_booking(engine, settings, rt):
    company("beauty")
    with TestClient(create_app(settings, rt, init=False)) as c:
        _panel(c, "place-beauty")
        card = c.get("/panel/card?via=book").text
        assert "Запишитесь сами — 24/7" in card and "Запись онлайн" in card
        assert "Запись 24/7 — напишите нам" in c.get("/panel/card").text
