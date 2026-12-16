"""Customer card details found by the second independent review of 16 Dec (the cards of #447).

- A hall's event counted as a visit on its morning, while the funnel says it is over only the day after (#448).
- A car hire's card said «Toyota Camry 70, гостей: 3»; the stays page shows no guests for a car.
- The customers list kept a dangling «·» after the phone of a customer with no chat (fixed on the card only).
- An order on the card showed its raw status, «new» or «done», instead of «Новый», «Выполнен»."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import customers, db
from joop.models import Business, Order, Staff, Stay
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_stays import TODAY
from .test_web import csrf_of

NURLAN = dict(customer_name="Нурлан", customer_phone="+996555101202", source="staff")


def _company(niche: str) -> tuple[int, Staff]:
    with db.new_session() as s:
        b = create_business(s, slug=f"d-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        return b.id, s.exec(select(Staff).where(Staff.business_id == b.id)).first()


def _stay(bid, room, day, days=1, guests=2):
    with db.new_session() as s:
        s.add(Stay(business_id=bid, staff_id=room.id, room_name=room.name, check_in=day, check_out=day + timedelta(days=days),
                   guests=guests, **NURLAN))
        s.commit()


def _panel(c, niche):
    c.cookies.clear()
    c.post("/login", data={"slug": f"d-{niche}", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})


def test_a_halls_event_is_a_visit_once_it_is_over(engine):
    bid, hall = _company("banquet")
    _stay(bid, hall, TODAY)  # tonight's wedding
    with db.new_session() as s:
        card = customers.cards(s, s.get(Business, bid))["555101202"]
    assert card.visits == 0 and card.last_visit is None
    _stay(bid, hall, TODAY - timedelta(days=1))  # last night's
    with db.new_session() as s:
        card = customers.cards(s, s.get(Business, bid))["555101202"]
    assert card.visits == 1 and card.last_visit.date() == TODAY - timedelta(days=1)


def test_a_car_has_no_guests_the_list_has_no_stray_dot_and_an_order_has_its_status_name(engine, settings, rt):
    bid, car = _company("carrental")
    _stay(bid, car, TODAY - timedelta(days=5), days=2, guests=3)
    shop, _ = _company("shop")
    with db.new_session() as s:
        s.add(Order(business_id=shop, customer_name="Нурлан", customer_phone="+996555101202", channel="telegram",
                    total=1500, status="done"))
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        _panel(c, "carrental")
        card = c.get("/panel/customers/555101202").text
        assert car.name in card and "гостей" not in card
        listing = c.get("/panel/customers").text
        assert "+996555101202</span>" in listing and "+996555101202 · </span>" not in listing
        _panel(c, "shop")
        card = c.get("/panel/customers/555101202").text
        assert "заказ на 1500 сом" in card and "· Выполнен" in card and "· done" not in card
