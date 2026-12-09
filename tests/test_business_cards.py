"""Printed materials: the business cards sheet (/panel/cards) and the promise every printed QR makes, by niche."""

import re

from fastapi.testclient import TestClient

from joop import db
from joop.models import Business
from joop.web.app import create_app

from .test_web import login


def _set(business_id: int, **fields):
    with db.new_session() as s:
        b = s.get(Business, business_id)
        for key, value in fields.items():
            setattr(b, key, value)
        s.add(b)
        s.commit()


def test_business_cards_sheet_has_ten_cards_and_never_the_examples_contacts(business, rt, settings):
    """Ten 90 × 50 mm cards on A4 with the chat's QR; the sign-up example's address and number stay off them."""
    _set(business.id, example_ok=False)  # the fixture's contacts equal the dental example's: still the example's here
    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)
        page = c.get("/panel/cards").text
        assert "size: A4" in page and page.count('class="card"') == 10 and page.count("<svg") == 10
        assert "https://joop.test/c/aktish" in page and "Отвечает <b>Joop AI</b>" in page
        assert "демо-адрес" not in page and "+996 555 000 000" not in page  # the example's contacts (dental/demo.yaml)
        assert "Телефон и адрес появятся на визитке" in page
        assert 'href="/panel/cards?via=telegram"' in page and 'href="/panel/card?via=web"' in page
        phone = re.search(r"@media screen and \(max-width: \d+px\) \{(.*?)\n\s*\}", page, re.S)
        assert phone and "width: auto" in phone.group(1) and "height: auto" in phone.group(1)
    _set(business.id, phone="+996 555 000 111", address="ул. Киевская 1", ig_username="aktish.dent")
    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)
        page = c.get("/panel/cards").text
        assert page.count("+996 555 000 111 · ул. Киевская 1") == 10 and page.count("@aktish.dent") == 10
        assert "Телефон и адрес появятся" not in page


def test_business_cards_follow_the_pick_like_the_counter_card(business, rt, settings):
    from .test_booking_page import _open

    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)
        page = c.get("/panel/cards?via=telegram").text  # no bot: the web chat and the note why
        assert "https://joop.test/c/aktish" in page and "Telegram-бот ещё не подключён" in page
        page = c.get("/panel/cards?via=book").text
        assert "Запись по ссылке выключена" in page and "Запишитесь сами" not in page
        _open(business.id)
        page = c.get("/panel/cards?via=book").text
        assert page.count("https://joop.test/m/aktish/book") >= 10 and "Запишитесь сами — 24/7" in page
        assert "Өзүңүз жазылыңыз" in page and 'href="/panel/card?via=book"' in page  # the A5 card keeps the pick
        assert 'href="/panel/cards?via=web"' in c.get("/panel/channels").text


def test_printed_promise_is_what_this_business_does(business, rt, settings):
    """A dentist's card promises a booking, a shop's an order, a hotel's a stay, a repair shop's an answer — on the
    counter card, the business cards, the sticker and the QR cards of the online page alike."""
    cases = {"dental": ("Запись 24/7 — напишите нам", "Жазылуу 24/7", "и запишем на свободное время",
                        "Цены, свободное время, запись", "Прайс и запись — наведите камеру"),
             "shop": ("Заказ 24/7 — напишите нам", "Буйрутма 24/7", "и примем заказ",
                      "Цены, наличие, заказ", "Каталог и заказ — наведите камеру"),
             "hotel": ("Бронь 24/7 — напишите нам", "Брондоо 24/7", "и забронируем даты",
                       "Цены, свободные даты, бронь", "Номера и цены и бронь — наведите камеру"),
             "repair": ("Ответим 24/7 — напишите нам", "24/7 жооп беребиз", "и примем заявку",
                        "Цены, сроки, заявка", "Прайс и заявка — наведите камеру")}
    for niche, (title, title_ky, does, topics, menu_hint) in cases.items():
        _set(business.id, niche=niche, menu_enabled=True)
        with TestClient(create_app(settings, rt, init=False)) as c:
            login(c)
            card = c.get("/panel/card").text
            assert f"<h1>{title}</h1>" in card and title_ky in card and does in card, niche
            cards = c.get("/panel/cards").text
            assert cards.count(title) == 10 and cards.count(title_ky) == 10, niche
            assert topics in c.get("/panel/sticker").text, niche
            assert menu_hint in c.get("/panel/menu/print").text, niche
