"""The customer pages in Kyrgyz stay in Kyrgyz: the price list's name over the page, and the chat on the site that the
page's links open. A sweep of all 50 spheres' pages in Kyrgyz (16.12) found the page titled «Прайс», «Каталог»,
«Номера и цены», and its «Сайттагы чат» opening the chat in Russian: the chat chose by the phone's language."""

import re

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import Business
from joop.niches import all_packs
from joop.presets import create_business
from joop.web import booking_page
from joop.web.app import create_app
from joop.web.menu import CATALOG_KY

from .conftest import NOW_UTC

CLOCK = {"t": 1_800_000_000.0}


@pytest.fixture(autouse=True)
def form_clock(monkeypatch):
    """The booking form's age is wall-clock seconds: the tests move this clock instead of sleeping."""
    CLOCK["t"] = 1_800_000_000.0
    monkeypatch.setattr(booking_page, "_now", lambda: CLOCK["t"])


def _published(slug: str, niche: str, **fields) -> None:
    with db.new_session() as s:
        create_business(s, slug=slug, name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        s.commit()
        b = s.exec(select(Business).where(Business.slug == slug)).first()
        b.menu_enabled, b.example_ok, b.bot_enabled = True, True, True
        for key, value in fields.items():
            setattr(b, key, value)
        s.add(b)
        s.commit()


def test_every_spheres_price_list_has_a_kyrgyz_name():
    assert not [p.catalog_label for p in all_packs().values() if p.catalog_label not in CATALOG_KY]


def test_a_kyrgyz_page_names_its_price_list_in_kyrgyz(engine, settings, rt):
    _published("salon", "beauty")
    _published("hotel", "hotel")
    _published("cakes", "bakery")
    with TestClient(create_app(settings, rt, init=False)) as c:
        for slug, ru, ky in (("salon", "Прайс", "Баалар"), ("hotel", "Номера и цены", "Бөлмөлөр жана баалар"),
                             ("cakes", "Меню и цены", "Меню жана баалар")):
            page = c.get(f"/m/{slug}?lang=ky").text
            assert f"<title>Тест — {ky}</title>" in page and f'<span class="muted small">{ky}</span>' in page
            assert ru not in page
            russian = c.get(f"/m/{slug}").text
            assert f"<title>Тест — {ru}</title>" in russian and ky not in russian


def _booked_page(c, slug: str, lang: str, phone: str) -> str:
    """Book the first free time on the page and return the «you are booked» page, which says where to write."""
    q = "&lang=ky" if lang == "ky" else ""
    slot = re.search(r'href="\?slot=(\d+)', c.get(f"/m/{slug}/book?{q[1:]}").text).group(1)
    form = c.get(f"/m/{slug}/book?slot={slot}{q}").text
    fields = dict(re.findall(r'<input type="hidden" name="(slot|t|lang)" value="([^"]*)"', form))
    CLOCK["t"] += 30
    done = c.post(f"/m/{slug}/book", data={**fields, "name": "Айбек", "phone": phone})
    assert "/book/" in str(done.url), "not booked"
    return done.text


def test_the_pages_chat_opens_in_the_language_the_page_is_in(engine, settings, rt):
    _published("salon", "beauty", page_booking=True, admin_chat_ids="555")
    with TestClient(create_app(settings, rt, init=False)) as c:
        ky = c.get("/m/salon?lang=ky").text
        assert 'href="https://joop.test/c/salon?lang=ky" rel="noopener">Жазып, жазылуу · Сайттагы чат</a>' in ky
        ru = c.get("/m/salon").text
        assert 'href="https://joop.test/c/salon" rel="noopener">Написать и записаться · Чат на сайте</a>' in ru
        assert "/c/salon?lang" not in ru  # a Russian page leaves the chat its own choice (the customer's last button)
        # booked on the page: «if plans change, write to us» leads to the chat in the same language
        assert 'href="https://joop.test/c/salon?lang=ky" rel="noopener">Сайттагы чат</a>' in _booked_page(c, "salon", "ky", "0555 123 456")
        assert 'href="https://joop.test/c/salon" rel="noopener">Чат на сайте</a>' in _booked_page(c, "salon", "ru", "0555 123 457")


def test_the_chat_takes_the_language_from_its_address(engine, settings, rt):
    _published("salon", "beauty")
    with TestClient(create_app(settings, rt, init=False)) as c:
        page = c.get("/c/salon?lang=ky").text
    # the address wins over the phone's language, and only a language the chat has (not «constructor»)
    assert "new URLSearchParams(location.search).get('lang')" in page
    assert "Object.prototype.hasOwnProperty.call(T, asked)" in page
    assert page.index("get('lang')") < page.index("if (!T[lang])")  # before the phone's language is asked


def test_the_cart_sends_its_list_to_the_chat_in_the_pages_language(engine, settings, rt):
    # the owner's button is a Telegram bot, which cannot take a ready message: the list goes to the site chat
    _published("shop", "shop", menu_chat_url="https://t.me/shop_bot")
    with TestClient(create_app(settings, rt, init=False)) as c:
        ky = c.get("/m/shop?lang=ky").text
        ru = c.get("/m/shop").text
    assert 'to = "https://joop.test/c/shop?lang=ky"' in ky and 'to = "https://joop.test/c/shop"' in ru
    # the list joins the address with «&» after «?lang=ky»: «…?lang=ky?text=…» lost both
    assert "main.href = to + (to.indexOf('?') < 0 ? '?' : '&') + 'text=' + encodeURIComponent(text);" in ky
