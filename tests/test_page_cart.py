"""A cart on the public page of a business that sells goods: pick how many, the main button sends the list.

Before, «Заказать» opened an empty chat and the customer typed every item by hand.
"""

import json

import pytest
from fastapi.testclient import TestClient

from joop import db
from joop.models import Business, Service
from joop.web.app import create_app
from joop.web.menu import cart_price, cart_url


@pytest.fixture
def client(settings, rt, engine):
    with TestClient(create_app(settings, rt, init=False)) as c:
        yield c


def test_only_a_plain_price_is_added_up():
    assert cart_price("500") == 500 and cart_price("1 200 сом") == 1200 and cart_price("1\u00a0200") == 1200
    assert cart_price("от 500") is None and cart_price("500–700") is None and cart_price("90 за 100 г") is None
    assert cart_price("") is None and cart_price("договорная") is None


def _b(niche="water", **fields):
    return Business(slug="x", name="X", niche=niche, **fields)


def test_the_list_goes_only_where_a_ready_message_can():
    base = "https://joop.kg"
    assert cart_url(_b(), base, "https://wa.me/996555123456?text=%D0%A1%D1%82%D0%BE%D0%BB") == "https://wa.me/996555123456"
    assert cart_url(_b(), base, "https://joop.kg/c/x") == "https://joop.kg/c/x"
    assert cart_url(_b(), base, "https://t.me/taza_suu_bot") == "https://joop.kg/c/x"  # a bot takes no ready message
    assert cart_url(_b(bot_enabled=False), base, "https://t.me/taza_suu") == ""  # nobody answers in the site chat
    assert cart_url(_b(), base, "") == "" and cart_url(_b("beauty"), base, "https://wa.me/996555123456") == ""


def test_the_page_of_a_shop_has_the_cart_and_a_salon_has_none(client, engine):
    with db.new_session() as s:
        shop = Business(slug="suu", name="Таза Суу", niche="water", phone="+996 555 123 456", menu_enabled=True, example_ok=True)
        salon = Business(slug="salon", name="Айпери", niche="beauty", phone="+996 555 123 457", menu_enabled=True, example_ok=True)
        s.add(shop)
        s.add(salon)
        s.commit()
        s.add(Service(business_id=shop.id, name="Вода 19 л", price="150"))
        s.add(Service(business_id=shop.id, name="Помпа", price="от 600"))
        s.add(Service(business_id=shop.id, name="Кулер", price="4 500", available=False))
        s.add(Service(business_id=salon.id, name="Стрижка", price="700"))
        s.commit()
    page = client.get("/m/suu?t=3").text
    assert 'data-name="Вода 19 л" data-price="150"' in page and 'data-name="Помпа" data-price=""' in page
    assert 'data-name="Кулер"' not in page  # not on sale: nothing to add
    assert 'to = "https://wa.me/996555123456"' in page and json.dumps("Стол 3: ") in page
    assert page.count('class="qty"') == 2 and '<div class="bar"><a href="https://wa.me/996555123456?text=' in page
    assert 'class="qty"' not in client.get("/m/salon").text
    assert "URLSearchParams(location.search).get('text')" in client.get("/c/suu").text
