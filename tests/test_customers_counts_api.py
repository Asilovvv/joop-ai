"""What a customer's history counts, past the panel's list (the second review of 16 Dec, after #467):

- the CSV of a sphere where customers only leave requests (a repair shop) still had «Визитов; Последний визит», which
  its list and card do not show;
- the app's «Клиенты» and the public API sent visits only, so a water delivery's customer with two orders read
  «визитов: 0». They now carry the orders and `counts`: what the sphere counts, as the panel's list does."""

from datetime import timedelta

from fastapi.testclient import TestClient

from joop import api, db
from joop.models import Business, Conversation, Order
from joop.presets import create_business
from joop.web.app import create_app
from joop.web.mobile import _login_fails

from .conftest import NOW_UTC
from .test_web import csrf_of


def _company(niche: str) -> int:
    with db.new_session() as s:
        b = create_business(s, slug=f"k-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.add(Conversation(business_id=b.id, channel="telegram", chat_id="9", customer_name="Нурлан",
                           customer_phone="+996555101202", last_customer_at=NOW_UTC))
        s.commit()
        return b.id


def _csv_head(c, slug: str) -> str:
    c.cookies.clear()
    c.post("/login", data={"slug": slug, "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
    return c.get("/panel/customers.csv").text.lstrip("﻿").splitlines()[0]


def test_the_csv_counts_what_the_list_counts(engine, settings, rt):
    for niche in ("repair", "beauty", "water"):
        _company(niche)
    with TestClient(create_app(settings, rt, init=False)) as c:
        heads = {niche: _csv_head(c, f"k-{niche}") for niche in ("repair", "beauty", "water")}
        rows = c.get("/panel/customers.csv").text.lstrip("﻿").splitlines()  # the water delivery's, signed in last
    assert heads["repair"] == "Имя;Телефон;Каналы;Последнее обращение;Сумма по прайсу, сом;Оценка;Теги;Заметка"
    assert heads["beauty"].startswith("Имя;Телефон;Каналы;Визитов;Последний визит;Последнее обращение")
    assert heads["water"].startswith("Имя;Телефон;Каналы;Заказов;Последний заказ;Последнее обращение")
    assert rows[1].split(";")[:4] == ["Нурлан", "+996555101202", "telegram", "0"]


def test_the_app_and_the_api_send_a_shops_orders(engine, settings, rt):
    bid = _company("water")
    with db.new_session() as s:
        for days in (20, 3):
            s.add(Order(business_id=bid, customer_name="Нурлан", customer_phone="+996555101202", channel="telegram",
                        total=300, status="done", created_at=NOW_UTC - timedelta(days=days)))
        s.add(Order(business_id=bid, customer_name="Нурлан", customer_phone="+996555101202", channel="telegram",
                    total=300, status="cancelled", created_at=NOW_UTC - timedelta(days=1)))  # a cancelled order is none
        row = s.get(Business, bid)
        key = api.new_key(row)
        s.add(row)
        s.commit()
    _company("beauty")
    _login_fails.clear()
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = c.post("/api/mobile/login", json={"company": "k-water", "password": "pass-12345"}).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        listed = c.get("/api/mobile/customers", headers=h).json()["customers"][0]
        card = c.get("/api/mobile/customers/555101202", headers=h).json()["customer"]
        public = c.get("/api/v1/customers", headers={"Authorization": f"Bearer {key}"}).json()["data"][0]
        salon = c.post("/api/mobile/login", json={"company": "k-beauty", "password": "pass-12345"}).json()["token"]
        salon_row = c.get("/api/mobile/customers", headers={"Authorization": f"Bearer {salon}"}).json()["customers"][0]
    last = (NOW_UTC - timedelta(days=3)).isoformat()
    for got in (listed, card, public):
        assert (got["counts"], got["order_count"], got["visits"]) == ("orders", 2, 0)
        assert got["last_order"].startswith(last[:16])
        # and its twin in the business's zone, as every time the app shows (Bishkek: UTC+6)
        assert got["last_order_local"] == (NOW_UTC - timedelta(days=3) + timedelta(hours=6)).isoformat()
    assert (salon_row["counts"], salon_row["order_count"]) == ("visits", 0)
