"""Neighbourhood groceries (joop/niches/grocery): a list becomes an order the code prices, the delivery fee and
its free threshold are the code's, goods by weight go in the step the item names, and «как обычно» repeats."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, reorders
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Business, Order, OrderLine, Service
from joop.niches import get_pack, picker_packs
from joop.presets import create_business
from joop.web.app import MORE, create_app, nav_for, nav_groups, nav_more
from joop.web.menu import action_label, people_title

from .conftest import NOW_UTC, FakeLLM
from .test_web import csrf_of

MILK, KEFIR, BREAD, EGGS, SUGAR = "Молоко 2,5%, 1 л", "Кефир 2,5%, 1 л", "Хлеб белый, буханка", "Яйца куриные, 10 шт.", "Сахар, 1 кг"
CHEESE, APPLES, TEA = "Сыр твёрдый, 200 г", "Яблоки, 1 кг", "Чай чёрный, 100 пакетиков"
HOME = "мкр Примерный 5, кв. 12, 2 подъезд, 3 этаж"


def store():
    with db.new_session() as s:
        b = create_business(s, slug="market", name="Мини-маркет", password="market-pass-1", niche="grocery", demo=True, now_utc=NOW_UTC)
        b.example_ok = True  # this store's catalogue is its own (it equals the example)
        s.commit()
        return b, {r.name: r for r in s.exec(select(Service).where(Service.business_id == b.id)).all()}


def order(lines, mode="delivery", address=HOME, comment=""):
    return AgentReply("Оформила заказ.", order={
        "lines": [{"item_id": item.id, "quantity": qty, "note": ""} for item, qty in lines], "mode": mode,
        "address": address if mode == "delivery" else "", "time": "", "name": "Айгуль", "phone": "0555898091", "comment": comment})


def say(business_id, text, llm, ext, chat="g1", now=NOW_UTC):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage("telegram", chat, "text", text, "", ext), lambda: llm, now)
        s.commit()
        return out


def test_the_pack_takes_orders_with_delivery_or_pickup_and_repeats_them():
    pack = get_pack("grocery")
    assert picker_packs()["grocery"].label == "Продуктовые магазины и мини-маркеты"
    assert pack.outcomes == {"order", "handoff"} and pack.order_modes == ("delivery", "pickup")
    assert pack.offers("repeat_order") and not pack.comes_to_client  # a store has a counter for the QR sign
    assert action_label(pack, "ru") == "Заказать" and people_title(pack, "ky") == "Курьерлер"
    assert any("шаг" in r for r in pack.rules) and any("табачн" in r for r in pack.rules)
    assert pack.examples() == ("Сколько стоит литр молока?", "Бир литр сүт канча турат?")


def test_a_list_is_priced_by_code_with_the_delivery_fee_and_its_free_threshold(engine):
    b, items = store()
    assert (b.min_order, b.delivery_fee, b.free_delivery_from) == (0, 100, 1500)
    assert items[KEFIR].sold_out and items[MILK].stock == 24 and items[CHEESE].price_value == 190
    llm = FakeLLM([order([(items[MILK], 2), (items[KEFIR], 1)]),
                   order([(items[MILK], 2), (items[BREAD], 1), (items[EGGS], 1), (items[SUGAR], 1)], comment="молоко посвежее"),
                   order([(items[TEA], 6)]),
                   order([(items[BREAD], 1), (items[MILK], 1)], mode="pickup"),
                   order([(items[CHEESE], 3), (items[APPLES], 2)], mode="pickup")])
    assert f"«{KEFIR}» сейчас нет в наличии" in say(b.id, "молоко и кефир", llm, "g1").reply  # nothing is ordered around it
    home = say(b.id, "молоко 2 литра, хлеб, десяток яиц, кило сахара", llm, "g2")
    free = say(b.id, "6 пачек чая", llm, "g3", chat="g2")
    counter = say(b.id, "хлеб и молоко, заберу сам", llm, "g4", chat="g3")
    weighed = say(b.id, "600 г сыра и 2 кг яблок, заберу", llm, "g5", chat="g4")
    system = llm.calls[0]["system"]
    assert "Условия заказа: доставка 100 сом; бесплатная доставка от 1500 сом." in system and "минимальная сумма" not in system
    assert "весовой: шаг 200 г" in system and "через чат их не оформляем" in system
    with db.new_session() as s:
        delivered, big, small, by_weight = (s.get(Order, out.order_id) for out in (home, free, counter, weighed))
        assert (delivered.total, delivered.delivery_fee, delivered.comment) == (480 + 100, 100, "молоко посвежее")
        assert (big.total, big.delivery_fee) == (6 * 260, 0)  # from 1 500 the delivery is free
        assert (small.mode, small.total, small.delivery_fee) == ("pickup", 135, 0)  # no minimum at the counter
        assert by_weight.total == 3 * 190 + 2 * 90  # three steps of 200 g and two of 1 kg
        assert s.get(Service, items[MILK].id).stock == 24 - 2 - 1
    assert home.reply.endswith("Сумма заказа: 580 сом, включая доставку 100 сом.")  # the customer sees what the fee is
    assert free.reply.endswith("Сумма заказа: 1 560 сом.") and counter.reply.endswith("Сумма заказа: 135 сом.")


def test_as_usual_brings_the_last_list_back_to_the_same_chat(engine):
    b, items = store()
    first = say(b.id, "молоко, хлеб, яйца", FakeLLM([order([(items[MILK], 2), (items[BREAD], 1), (items[EGGS], 1)])]), "g1")
    llm = FakeLLM([AgentReply("Как в прошлый раз: 2 молока, хлеб и яйца на мкр Примерный 5?")])
    say(b.id, "Как обычно", llm, "g2", now=NOW_UTC + timedelta(days=7))
    system = llm.calls[0]["system"]
    assert f"Прошлый заказ этого клиента №{first.order_id}" in system and f"[{items[MILK].id}] {MILK} × 2" in system
    assert f"доставка: {HOME}" in system


def test_a_new_store_gets_orders_stock_and_the_cart_and_no_booking_sections(settings, rt, engine):
    b, _ = store()
    groups = dict(nav_groups(nav_for(b), nav_more(b)))
    main = {k for title, entries in groups.items() if title != MORE for _, k, _ in entries}
    assert {"orders", "stock", "services", "menu"} <= main
    assert not {"bookings", "slots", "staff", "stays", "jobs"} & {k for _, k, _ in nav_for(b)}
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert 'value="grocery"' in c.get("/signup").text
        c.post("/login", data={"slug": "market", "password": "market-pass-1", "csrf": csrf_of(c.get("/login").text)})
        assert "<h1>Каталог</h1>" in c.get("/panel/services").text
        c.post("/panel/menu", data={"enabled": "1", "chat_url": "", "csrf": csrf_of(c.get("/panel/menu").text)})
        page = c.get("/m/market").text
        assert page.count('class="qty"') == 13  # everything on sale; the kefir that ran out has no «+»
        assert f'data-name="{MILK}" data-price="95"' in page and f'data-name="{KEFIR}"' not in page
        assert ">Заказать</a>" in page
        assert "Напишите ваш вопрос: цены, наличие, заказ.</div>" in c.get("/c/market").text


def test_a_customer_who_collects_is_not_promised_a_delivery(engine):
    """Independent review of 9 Dec: the «повторить заказ?» reminder said «оформим на тот же адрес» to a grocery
    customer who had collected her orders at the counter."""
    b, items = store()
    with db.new_session() as s:
        pickup = Order(id=901, business_id=b.id, mode="pickup", created_at=NOW_UTC)
        delivered = Order(id=902, business_id=b.id, mode="delivery", address=HOME, created_at=NOW_UTC)
        line = [OrderLine(order_id=901, item_id=items[BREAD].id, name=BREAD, quantity=1, unit_price=40)]
        business = s.get(Business, b.id)
        ru, ky = reorders.text(business, pickup, line, False), reorders.text(business, pickup, line, True)
        assert "Ответьте «да» — оформим, заберёте сами, как в прошлый раз." in ru and "адрес" not in ru
        assert "өзүңүз алып кетесиз" in ky and "дарекке" not in ky
        assert "оформим на тот же адрес" in reorders.text(business, delivered, line, False)  # water and delivery as before
        assert "ошол эле дарекке жөнөтөбүз" in reorders.text(business, delivered, line, True)
