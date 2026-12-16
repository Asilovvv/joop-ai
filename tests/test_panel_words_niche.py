"""Panel pages speak of what the business does: a hotel has «брони», a print shop «заказы», a taxi «заявки».

Found walking the demo server's example companies, 8 spheres, every panel page: the customers, test chat, settings,
billing, broadcasts, staff access, API and free-times pages of every sphere said «записи», «свободные окна», «при
записи», «Врач заболел». The API page of a business that books no time offered «Запись через API», which can only
book a free time, and the billing page promised a signature «при записи» that such a business never makes."""

import re

import pytest
from fastapi.testclient import TestClient

from joop import billing, db
from joop.niches import all_packs, get_pack, joined
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of

PAGES = ("/panel/customers", "/panel/try", "/panel/settings", "/panel/billing", "/panel/broadcasts", "/panel/accounts",
         "/panel/api", "/panel/channels")


def company(niche: str) -> None:
    with db.new_session() as s:
        b = create_business(s, slug=f"w-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.add(b)
        billing.start_trial(s, b, 14, NOW_UTC, "signup")  # as after a sign-up: the billing page offers the free plan
        s.commit()


def main_text(html: str) -> str:
    html = html.split("<main", 1)[-1].split("</main>", 1)[0]
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def pages_of(settings, rt, niche: str, paths=PAGES) -> dict[str, str]:
    company(niche)
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = csrf_of(c.get("/login").text)
        assert c.post("/login", data={"slug": f"w-{niche}", "password": "pass-12345", "csrf": token},
                      follow_redirects=False).status_code == 303
        return {path: main_text(c.get(path).text) for path in paths}


@pytest.mark.parametrize("niche,result", [("hotel", "брон"), ("taxi", "заяв"), ("customgoods", "заказ")])
def test_a_business_that_books_no_time_reads_no_booking_words(niche, result, engine, settings, rt):
    pages = pages_of(settings, rt, niche)
    for path, text in pages.items():
        for word in ("запис", "Запис", "свободные окна", "/gaps", "Врач"):
            assert word not in text, (path, word, text[text.find(word) - 80:text.find(word) + 80])
    assert result in pages["/panel/customers"] and result in pages["/panel/settings"]
    assert "в первом сообщении диалога — так о нас узнают" in pages["/panel/billing"]
    assert "API" in pages["/panel/api"] and "/api/v1/slots" not in pages["/panel/api"]
    assert "/api/v1/bookings" not in pages["/panel/api"] and "booking.created" not in pages["/panel/api"]


def test_a_hotel_s_pages_name_its_stays(engine, settings, rt):
    pages = pages_of(settings, rt, "hotel")
    assert "Карточки собирает ИИ из диалогов и броней" in pages["/panel/customers"]
    assert "Брони и заявки из теста видны в панели" in pages["/panel/try"]
    assert "О новых бронях и заявках ИИ пишет в Telegram" in pages["/panel/settings"]
    assert "/today — сводка на сегодня, /week — 7 дней в цифрах." in pages["/panel/settings"]
    assert "Сотрудники работают с диалогами, бронями, заявками, прайсом и вопросами." in pages["/panel/accounts"]
    assert "Заявки и клиенты сами уходят" in pages["/panel/api"]  # stays are not sent anywhere yet: not promised
    assert "свободные даты" in pages["/panel/broadcasts"] and "оформит бронь" in pages["/panel/broadcasts"]
    # amoCRM gets bookings, requests and orders (joop/crm.py): a hotel's stays are not promised there
    assert "Каждая заявка, которую принял ИИ, появится в вашей amoCRM" in pages["/panel/channels"]


def test_a_clinic_s_pages_are_as_they_were(engine, settings, rt):
    pages = pages_of(settings, rt, "dental", PAGES + ("/panel/slots",))
    assert "Карточки собирает ИИ из диалогов и записей" in pages["/panel/customers"]
    assert "Записи и заявки из теста видны в панели" in pages["/panel/try"]
    assert "О новых записях и заявках ИИ пишет в Telegram" in pages["/panel/settings"]
    assert "/gaps — свободные окна и кого пригласить" in pages["/panel/settings"]
    assert "в первом сообщении диалога и при записи" in pages["/panel/billing"]
    assert "свободные окна на неделю" in pages["/panel/broadcasts"] and "запишет его" in pages["/panel/broadcasts"]
    assert "Сотрудники работают с диалогами, записями, заявками, прайсом и вопросами." in pages["/panel/accounts"]
    assert "Записи, заявки и клиенты сами уходят" in pages["/panel/api"]
    assert "Разрешить запись через API" in pages["/panel/api"] and "/api/v1/bookings" in pages["/panel/api"]
    assert "Каждая запись и заявка, которые принял ИИ, появятся в вашей amoCRM" in pages["/panel/channels"]
    assert "Кто-то не выйдет или место закрыто на весь день" in pages["/panel/slots"]
    assert "Если клиент записался по телефону" in pages["/panel/slots"]


def test_a_cafe_s_pages_name_orders_and_reservations(engine, settings, rt):
    pages = pages_of(settings, rt, "restaurant", PAGES + ("/panel/slots",))
    assert "Карточки собирает ИИ из диалогов, заказов и броней" in pages["/panel/customers"]
    assert "О новых заказах, бронях и заявках ИИ пишет в Telegram" in pages["/panel/settings"]
    assert "в первом сообщении диалога и при брони" in pages["/panel/billing"]
    assert "Если место забронировали по телефону" in pages["/panel/slots"] and "Врач заболел" not in pages["/panel/slots"]


def test_an_api_booking_switched_on_before_can_still_be_switched_off(engine, settings, rt):
    company("hotel")
    with db.new_session() as s:
        from joop.models import Business
        from sqlmodel import select

        b = s.exec(select(Business).where(Business.slug == "w-hotel")).one()
        b.api_booking = True
        s.add(b)
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = csrf_of(c.get("/login").text)
        c.post("/login", data={"slug": "w-hotel", "password": "pass-12345", "csrf": token})
        assert 'value="booking_off"' in c.get("/panel/api").text


@pytest.mark.parametrize("niche", sorted(all_packs()))
def test_every_sphere_names_its_results(niche):
    pack = get_pack(niche)
    for case in ("nom", "gen", "prep", "ins"):
        words = pack.results(case, leads=True)
        assert words and len(set(words)) == len(words)
    assert joined(["a"]) == "a" and joined(["a", "b"]) == "a и b" and joined(["a", "b", "c"]) == "a, b и c"
