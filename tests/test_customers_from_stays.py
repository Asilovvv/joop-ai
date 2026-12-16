"""A hotel's, a yurt camp's, a car hire's and a hall's customer cards include the stays (review of 16 Dec).

The customers page says the cards are assembled «из диалогов и броней», but they were built from bookings, orders and
dialogues only: a guest booked by staff from a phone call had no card, a returning guest showed 0 visits, and
/api/v1/customers and the app missed both."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import api, customers, db
from joop.models import Business, Conversation, Staff, Stay
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC, FakeLLM
from .test_stays import TODAY, hotel, say, stay
from .test_web import csrf_of

NURLAN = dict(customer_name="Нурлан", customer_phone="+996555101202", source="staff")


def _guest(business_id, room, check_in, nights=2, guests=2, status="booked", **who):
    with db.new_session() as s:
        row = Stay(business_id=business_id, staff_id=room.id, room_name=room.name, check_in=check_in,
                   check_out=check_in + timedelta(days=nights), guests=guests, status=status, **who)
        s.add(row)
        s.commit()
        return row.id


def _panel(c, slug="hotel", password="hotel-pass"):
    c.post("/login", data={"slug": slug, "password": password, "csrf": csrf_of(c.get("/login").text)})


def test_a_guest_booked_by_staff_has_a_card_and_her_stays_are_her_visits(engine):
    b, rooms = hotel()
    standard, cottage = rooms["Стандартный номер"], rooms["Коттедж"]
    _guest(b.id, standard, TODAY - timedelta(days=40), **NURLAN)  # stayed in autumn
    _guest(b.id, cottage, TODAY - timedelta(days=1), **NURLAN)  # in the cottage since yesterday
    _guest(b.id, standard, TODAY + timedelta(days=5), **NURLAN)  # coming next week: not a visit yet
    _guest(b.id, standard, TODAY - timedelta(days=20), status="cancelled", **NURLAN)  # on the card, not a visit
    with db.new_session() as s:
        rows = customers.listing(s, s.get(Business, b.id))
    assert [c.key for c in rows] == ["555101202"]
    c = rows[0]
    assert c.name == "Нурлан" and c.phone == "+996555101202" and len(c.stays) == 4
    assert c.visits == 2 and c.last_visit.date() == TODAY - timedelta(days=1)
    assert c.spend_som == 0  # a room's price line is per night and named apart from the room: no sum is guessed
    assert customers.export_csv(rows, b.timezone).splitlines()[1].split(";")[3] == "2"  # «Визитов» in the CSV


def test_a_stay_from_a_chat_joins_its_dialogue_and_a_test_chat_stay_is_on_no_card(engine):
    b, rooms = hotel()
    out = say(b.id, "Стандарт, Алмаз 0555667788", FakeLLM([stay(rooms["Стандартный номер"].id, days_from=1, nights=2)]), "p1")
    _guest(b.id, rooms["Коттедж"], TODAY - timedelta(days=3), customer_name="Тест", customer_phone="+996555000999",
           channel="console")
    with db.new_session() as s:
        cards = customers.cards(s, s.get(Business, b.id))
    assert "555000999" not in cards
    c = cards["555667788"]
    assert len(c.conversations) == 1 and [st.id for st in c.stays] == [out.stay_id] and c.visits == 0  # check-in tomorrow


def test_the_panel_card_lists_the_stays_in_the_spheres_words(engine, settings, rt):
    b, rooms = hotel()
    d1 = TODAY - timedelta(days=30)
    _guest(b.id, rooms["Семейный номер"], d1, nights=3, guests=4, **NURLAN)
    with db.new_session() as s:
        s.add(Conversation(business_id=b.id, channel="telegram", chat_id="77", customer_name="Айгуль",
                           customer_phone="+996700111222", last_customer_at=NOW_UTC))
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        _panel(c)
        listing = c.get("/panel/customers").text
        assert 'href="/panel/customers/555101202"' in listing and "Нурлан" in listing
        card = c.get("/panel/customers/555101202").text
        assert "<h2>Брони</h2>" in card and "вручную" in card and "записал" not in card
        assert "+996555101202</p>" in card and ">1</b><span>визит</span>" in card  # no dangling «·», no «1 визитов»
        assert f"{d1:%d.%m.%Y}–{d1 + timedelta(days=3):%d.%m.%Y} — Семейный номер, гостей: 4" in card
        assert "Записей и заказов пока нет" not in card
        assert "Броней пока нет." in c.get("/panel/customers/700111222").text  # a guest who only wrote


def test_a_halls_card_shows_the_date_of_the_event(engine, settings, rt):
    with db.new_session() as s:
        b = create_business(s, slug="toi", name="Той-холл", password="hall-pass-123", niche="banquet", demo=True,
                            now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        hall = s.exec(select(Staff).where(Staff.business_id == b.id)).first()
        bid = b.id
    day = TODAY - timedelta(days=7)
    _guest(bid, hall, day, nights=1, guests=120, **NURLAN)
    with TestClient(create_app(settings, rt, init=False)) as c:
        _panel(c, "toi", "hall-pass-123")
        card = c.get("/panel/customers/555101202").text
    assert f"{day:%d.%m.%Y} — {hall.name}, гостей: 120" in card and f"{day:%d.%m.%Y}–" not in card


def test_the_api_and_the_app_see_the_guest(engine, settings, rt):
    b, rooms = hotel()
    _guest(b.id, rooms["Коттедж"], TODAY - timedelta(days=2), **NURLAN)
    with db.new_session() as s:
        row = s.get(Business, b.id)
        key = api.new_key(row)
        s.add(row)
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        data = c.get("/api/v1/customers", headers={"Authorization": f"Bearer {key}"}).json()["data"]
        assert [(x["name"], x["visits"], x["last_visit_local"][:10]) for x in data] == [
            ("Нурлан", 1, (TODAY - timedelta(days=2)).isoformat())]
        token = c.post("/api/mobile/login", json={"company": "hotel", "password": "hotel-pass"}).json()["token"]
        card = c.get("/api/mobile/customers/555101202", headers={"Authorization": f"Bearer {token}"}).json()["customer"]
    assert card["visits"] == 1 and [(x["room"], x["nights"], x["manual"]) for x in card["stays"]] == [("Коттедж", 2, True)]
    assert card["stay_kind"] == "room"  # the app shows a hall's one date and a car without guests by it
