"""Words and choices a sphere cannot use, found by the sweep of 16 Dec over all fifty spheres' panel pages.

- The counter card offered a shop, a hotel or a taxi «Запись онлайн» while their page was closed: the reason
  «page is closed» was checked before «this sphere does not book on the page».
- «Склад» told a salon, a hotel or a taxi that the AI «спишет при заказе, вернёт при отмене»: they take no orders in
  the chat, so their counts change only by a recount.
- The launch checklist told a repair shop, a flower shop, an events agency or a tour operator that the AI does not
  book with the example people: nobody is booked there at all.
"""

from fastapi.testclient import TestClient

from joop import checklist_ky, db, page_booking
from joop.models import Business
from joop.niches import get_pack
from joop.presets import create_business
from joop.timeutil import utcnow
from joop.web.app import create_app
from joop.web.saas import checklist

from .conftest import NOW_UTC
from .test_web import csrf_of


def _company(niche: str, menu: bool = False) -> int:
    with db.new_session() as s:
        b = create_business(s, slug=f"w-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.menu_enabled = menu
        s.commit()
        return b.id


def _panel(c, niche: str):
    c.cookies.clear()
    c.post("/login", data={"slug": f"w-{niche}", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})


def test_a_sphere_that_does_not_book_is_never_offered_booking_on_the_counter_card(engine, settings, rt):
    for niche in ("hotel", "water", "taxi"):
        bid = _company(niche)
        with db.new_session() as s:
            b = s.get(Business, bid)
            assert page_booking.unavailable(s, b, utcnow()) == "niche", niche  # closed page or not
            b.menu_enabled = True
            assert page_booking.unavailable(s, b, utcnow()) == "niche", niche
    _company("beauty")
    with TestClient(create_app(settings, rt, init=False)) as c:
        for niche in ("hotel", "water", "taxi"):
            _panel(c, niche)
            card = c.get("/panel/card").text
            assert "Запись онлайн" not in card and "via=book" not in card, niche
        _panel(c, "beauty")
        card = c.get("/panel/card?via=book").text
        assert 'href="/panel/card?via=book"' in card  # a salon books on its page once it is open
        assert "Запись по ссылке выключена — откройте страницу в разделе «Прайс онлайн» и включите там «Клиенты записываются сами»" in card


def test_the_stock_page_promises_orders_only_where_the_chat_takes_them(engine, settings, rt):
    for niche in ("beauty", "hotel", "water"):
        _company(niche)
    with TestClient(create_app(settings, rt, init=False)) as c:
        for niche in ("beauty", "hotel"):
            _panel(c, niche)
            page = c.get("/panel/stock").text
            assert "спишет при заказе" not in page and "Заказов в чате у вашей сферы нет" in page, niche
            assert "на нуле ИИ перестанет её предлагать" in page
        _panel(c, "water")
        page = c.get("/panel/stock").text
        assert "спишет при заказе, вернёт при отмене" in page and "Заказов в чате у вашей сферы нет" not in page


def test_the_example_people_note_speaks_of_booking_only_where_customers_book(engine):
    hints = {}
    for niche in ("repair", "florist", "events", "tours", "beauty"):
        bid = _company(niche)
        with db.new_session() as s:
            b = s.get(Business, bid)
            steps = checklist(s, b, NOW_UTC)
            step = next(x for x in steps if x["key"] == "staff")
            ky = next(x for x in checklist_ky.kyrgyz([dict(x) for x in steps], b, get_pack(niche)) if x["key"] == "staff")
            assert step["example_count"], niche  # the sign-up example brought people to replace
            hints[niche] = (step["hint"], ky["hint"])
    for niche in ("repair", "florist", "events", "tours"):
        ru, ky = hints[niche]
        assert "запис" not in ru and "настоящим клиентам ИИ этих людей не называет. Впишите своих" in ru, niche
        assert "жазбайт" not in ky and "атабайт. Өзүңүздүкүлөрдү" in ky, niche
    ru, ky = hints["beauty"]
    assert "не называет и к ним не записывает. Впишите своих" in ru and "атабайт жана аларга жазбайт." in ky
