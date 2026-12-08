"""Market stalls (joop/niches/bazaar): a size series and one retail pair are different catalogue items, the code
counts both shelves, and an order sent by cargo is a delivery to a city with no fee of ours."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Business, Order, Service
from joop.niches import get_pack, picker_packs
from joop.presets import create_business
from joop.web.app import MORE, create_app, nav_for, nav_groups, nav_more
from joop.web.menu import action_label, people_title

from .conftest import NOW_UTC, FakeLLM
from .test_web import csrf_of

SERIES = "Кроссовки женские белые, линейка 36–41 (6 пар)"
PAIR_37 = "Кроссовки женские белые, 1 пара (розница), размер 37"
PAIR_38 = "Кроссовки женские белые, 1 пара (розница), размер 38"
BOOTS = "Сапоги женские зимние, линейка 36–40 (5 пар)"
SLIPPERS = "Тапочки домашние, упаковка 12 пар"


def stall():
    with db.new_session() as s:
        b = create_business(s, slug="obuv", name="Обувь Оптом", password="obuv-pass-123", niche="bazaar", demo=True, now_utc=NOW_UTC)
        b.example_ok = True  # this stall's catalogue is its own (it equals the example)
        s.commit()
        items = {r.name: r for r in s.exec(select(Service).where(Service.business_id == b.id)).all()}
        return b, items


def order(lines, mode="pickup", address=""):
    return AgentReply("Оформила заказ, продавец подтвердит.", order={
        "lines": [{"item_id": item_id, "quantity": qty, "note": ""} for item_id, qty in lines], "mode": mode,
        "address": address, "time": "", "name": "Улан", "phone": "0555565759", "comment": ""})


def say(business_id, text, llm, ext, chat="b1"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage("telegram", chat, "text", text, "", ext), lambda: llm, NOW_UTC)
        s.commit()
        return out


def test_the_pack_sells_and_takes_wholesale_buyers_and_books_nothing():
    pack = get_pack("bazaar")
    assert picker_packs()["bazaar"].label == "Торговля на рынках: Дордой, опт и розница"
    assert pack.outcomes == {"order", "lead", "handoff"} and pack.order_modes == ("pickup", "delivery")
    assert pack.lead_label == "Заявка оптового покупателя" and "город" in pack.lead_fields
    assert action_label(pack, "ru") == "Заказать" and people_title(pack, "ky") == "Сатуучулар"
    assert any("линейк" in r.lower() for r in pack.rules) and any("карго" in r.lower() for r in pack.rules)
    assert pack.examples() == ("Сколько стоит линейка белых женских кроссовок?", "Балдардын кышкы өтүгүнүн линейкасы канча турат?")


def test_a_series_and_a_retail_pair_are_counted_on_their_own_shelves(engine):
    b, items = stall()
    series, pair, gone, off_sale, slippers = (items[n] for n in (SERIES, PAIR_37, PAIR_38, BOOTS, SLIPPERS))
    assert (series.price_value, series.stock, pair.price_value, pair.stock) == (5400, 20, 1300, 4)
    assert (gone.stock, gone.available, gone.sold_out) == (0, False, True) and not off_sale.available
    llm = FakeLLM([order([(pair.id, 5)]), order([(gone.id, 1)]), order([(off_sale.id, 1)]),
                   order([(series.id, 3), (slippers.id, 2), (pair.id, 1)])])
    too_many = say(b.id, "5 пар 37 размера", llm, "o1")
    assert too_many.order_id is None and f"«{PAIR_37}» осталось 4 шт." in too_many.reply  # the retail shelf, not the series'
    system = llm.calls[0]["system"]
    assert f"[{series.id}] {SERIES}" in system and "опт: 900 сом за пару" in system
    assert f"Сейчас нет в наличии (не предлагай): {BOOTS}" in system or BOOTS in system.split("Сейчас нет в наличии")[1]
    assert f"«{PAIR_38}» сейчас нет в наличии" in say(b.id, "пару 38", llm, "o2").reply
    assert f"«{BOOTS}» сейчас нет в наличии" in say(b.id, "линейку сапог", llm, "o3").reply
    ok = say(b.id, "3 линейки кроссовок, 2 упаковки тапочек и пару 37. Улан, 0555 565 759", llm, "o4")
    assert ok.order_id and ok.reply.endswith("Сумма заказа: 21 100 сом.")  # 3 × 5 400 + 2 × 1 800 + 1 300, counted by code
    with db.new_session() as s:
        assert (s.get(Service, series.id).stock, s.get(Service, slippers.id).stock, s.get(Service, pair.id).stock) == (17, 28, 3)


def test_an_order_by_cargo_is_a_delivery_to_a_city_and_carries_no_fee_of_ours(engine):
    b, items = stall()
    boots = items["Ботинки детские зимние, линейка 27–32 (6 пар)"]
    llm = FakeLLM([order([(boots.id, 5)], mode="delivery"),
                   order([(boots.id, 5)], mode="delivery", address="Алматы, карго «Пример», получатель Айдана")])
    no_city = say(b.id, "5 линеек ботинок, отправьте карго", llm, "c1")
    assert no_city.order_id is None and "адрес доставки" in no_city.reply
    sent = say(b.id, "Алматы, карго «Пример», получатель Айдана, 0555 787 981", llm, "c2")
    assert sent.order_id and sent.reply.endswith("Сумма заказа: 24 000 сом.")
    with db.new_session() as s:
        saved = s.get(Order, sent.order_id)
        assert (saved.mode, saved.delivery_fee, saved.total) == ("delivery", 0, 24000) and "карго «Пример»" in saved.address


def test_a_new_stall_gets_orders_stock_and_buyers_requests_and_no_booking_sections(settings, rt, engine):
    b, _ = stall()
    groups = dict(nav_groups(nav_for(b), nav_more(b)))
    main = {k for title, entries in groups.items() if title != MORE for _, k, _ in entries}
    assert {"orders", "leads", "stock", "services", "menu"} <= main
    assert not {"bookings", "slots", "staff", "stays", "jobs"} & {k for _, k, _ in nav_for(b)}
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert 'value="bazaar"' in c.get("/signup").text
        c.post("/login", data={"slug": "obuv", "password": "obuv-pass-123", "csrf": csrf_of(c.get("/login").text)})
        prices = c.get("/panel/services").text
        assert "<h1>Каталог</h1>" in prices and SERIES in prices and PAIR_37 in prices
        c.post("/panel/menu", data={"enabled": "1", "chat_url": "", "csrf": csrf_of(c.get("/panel/menu").text)})
        page = c.get("/m/obuv").text
        assert page.count('class="qty"') == 5  # the cart: every item on sale, the series and the retail pairs alike
        assert f'data-name="{SERIES}" data-price="5400"' in page and f'data-name="{PAIR_38}"' not in page
        assert ">Заказать</a>" in page
        assert "Напишите ваш вопрос: цены, наличие, заказ.</div>" in c.get("/c/obuv").text
