"""«Клиенты» counts what the sphere's customers do: orders for a shop, visits for a salon, nothing for a repair shop.

A shop's or a water delivery's customer list said «Визитов: 0» and «Последний визит: —» for every customer however
much they bought, and so did the card and the CSV export; a repair shop's requests are no visits either."""

from datetime import timedelta

from fastapi.testclient import TestClient

from joop import customers, db
from joop.models import Conversation, Order
from joop.niches import get_pack
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of


def _company(niche: str) -> int:
    with db.new_session() as s:
        b = create_business(s, slug=f"o-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        s.add(Conversation(business_id=b.id, channel="telegram", chat_id="9", customer_name="Нурлан",
                           customer_phone="+996555101202", last_customer_at=NOW_UTC))
        s.commit()
        return b.id


def test_a_shop_counts_orders_a_salon_visits_a_repair_shop_neither(engine, settings, rt):
    assert [customers.counted(get_pack(n)) for n in ("water", "beauty", "hotel", "restaurant", "repair")] == [
        "orders", "visits", "visits", "visits", ""]
    shop = _company("water")
    with db.new_session() as s:
        for days, status in ((20, "done"), (3, "done"), (1, "cancelled")):
            s.add(Order(business_id=shop, customer_name="Нурлан", customer_phone="+996555101202", channel="telegram",
                        total=300, status=status, created_at=NOW_UTC - timedelta(days=days)))
        s.commit()
    _company("repair")
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "o-water", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
        listing = c.get("/panel/customers").text
        assert "<th>Заказов</th><th>Последний заказ</th>" in listing and "Визитов" not in listing
        assert '<td class="mono">2</td>' in listing and "01.11.2026" in listing  # the cancelled one is no order
        card = c.get("/panel/customers/555101202").text
        assert "<b>2</b><span>заказа</span>" in card and "<b>01.11</b><span>последний заказ</span>" in card
        assert "визит" not in card
        export = c.get("/panel/customers.csv").text
        assert "Заказов;Последний заказ" in export and ";2;01.11.2026;" in export
        c.cookies.clear()
        c.post("/login", data={"slug": "o-repair", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
        listing = c.get("/panel/customers").text
        assert "Визитов" not in listing and "Заказов" not in listing and "Нурлан" in listing
        assert "последний визит" not in c.get("/panel/customers/555101202").text
