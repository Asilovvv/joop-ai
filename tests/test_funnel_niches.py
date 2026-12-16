"""The funnel speaks of what this business does, and moves on what really happens in it.

Found walking the demo server's example companies: a hotel's, a taxi's and a print shop's «Воронка» said «Записан»,
«заявок стали записью», «записей дошли до визита», and «время визита прошло — «пришёл»». A hotel's request that
became a stay never moved at all (the funnel looked for bookings and orders only), an order never got past «Записан»,
and a taxi's request could only be moved by hand while the page said the AI moves the stages itself."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, funnel
from joop.models import Business, Conversation, Lead, Order, Staff, Stay
from joop.niches import all_packs, get_pack
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of

BOOKING_WORDS = ("Записан", "записью", "до визита", "время визита", "Пришёл")


def company(niche: str) -> int:
    with db.new_session() as s:
        b = create_business(s, slug=f"f-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.add(b)
        s.commit()
        return b.id


def lead_in_new_chat(s, business_id: int, chat: str, kind: str = "lead") -> Lead:
    conv = Conversation(business_id=business_id, channel="telegram", chat_id=chat, customer_name="Айбек", last_customer_at=NOW_UTC)
    s.add(conv)
    s.flush()
    lead = Lead(business_id=business_id, conversation_id=conv.id, kind=kind, summary=f"заявка {chat}", channel="telegram",
                created_at=NOW_UTC - timedelta(days=3))
    s.add(lead)
    s.flush()
    return lead


def page(settings, rt, niche: str) -> str:
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = csrf_of(c.get("/login").text)
        r = c.post("/login", data={"slug": f"f-{niche}", "password": "pass-12345", "csrf": token}, follow_redirects=False)
        assert r.status_code == 303
        return c.get("/panel/funnel").text


def test_a_hotel_request_moves_to_a_stay_and_to_the_check_in(engine, settings, rt):
    bid = company("hotel")
    with db.new_session() as s:
        room = s.exec(select(Staff).where(Staff.business_id == bid)).first()
        came, coming, nothing = (lead_in_new_chat(s, bid, chat) for chat in ("1", "2", "3"))
        for lead, check_in in ((came, date(2026, 11, 3)), (coming, date(2026, 11, 20))):
            s.add(Stay(business_id=bid, staff_id=room.id, room_name=room.name, check_in=check_in,
                       check_out=check_in + timedelta(days=2), conversation_id=lead.conversation_id, channel="telegram",
                       created_at=NOW_UTC - timedelta(days=2)))
        s.commit()
        assert funnel.advance(s, s.get(Business, bid), NOW_UTC) == 3  # booked twice, one of them checked in
        s.commit()
        stages = {x.summary: x.stage for x in s.exec(select(Lead).where(Lead.business_id == bid)).all()}
        assert stages == {"заявка 1": "visited", "заявка 2": "booked", "заявка 3": "new"}
    text = page(settings, rt, "hotel")
    assert "Забронировал" in text and "Заселился" in text and "заявок стали бронью" in text and "броней дошли до заезда" in text
    for word in BOOKING_WORDS:
        assert word not in text, word



def test_a_halls_event_is_over_only_the_day_after(engine, settings, rt):
    """«Мероприятие прошло» on the morning of a wedding was untrue (review of 16 Dec): a hall's event counts from the
    day after its date. A hotel guest still counts as checked in on the check-in day."""
    bid = company("banquet")
    today = date(2026, 11, 4)  # NOW_UTC in Bishkek
    with db.new_session() as s:
        hall = s.exec(select(Staff).where(Staff.business_id == bid)).first()
        tonight, last_night = (lead_in_new_chat(s, bid, chat) for chat in ("1", "2"))
        for lead, day in ((tonight, today), (last_night, today - timedelta(days=1))):
            s.add(Stay(business_id=bid, staff_id=hall.id, room_name=hall.name, check_in=day, check_out=day + timedelta(days=1),
                       conversation_id=lead.conversation_id, channel="telegram", created_at=NOW_UTC - timedelta(days=2)))
        s.commit()
        assert funnel.advance(s, s.get(Business, bid), NOW_UTC) == 3  # both booked, one of them over
        s.commit()
        stages = {x.summary: x.stage for x in s.exec(select(Lead).where(Lead.business_id == bid)).all()}
        assert stages == {"заявка 1": "booked", "заявка 2": "visited"}
    text = page(settings, rt, "banquet")
    assert "Мероприятие прошло" in text and "прошёл день мероприятия без отмены" in text
    assert "наступил день мероприятия" not in text

def test_an_order_moves_on_when_it_is_done(engine, settings, rt):
    bid = company("customgoods")
    with db.new_session() as s:
        done, placed = lead_in_new_chat(s, bid, "1"), lead_in_new_chat(s, bid, "2")
        s.add(Order(business_id=bid, conversation_id=done.conversation_id, channel="telegram", total=900, status="done",
                    created_at=NOW_UTC - timedelta(days=2)))
        s.add(Order(business_id=bid, conversation_id=placed.conversation_id, channel="telegram", total=500, status="accepted",
                    created_at=NOW_UTC - timedelta(days=2)))
        s.commit()
        funnel.advance(s, s.get(Business, bid), NOW_UTC)
        s.commit()
        stages = {x.summary: x.stage for x in s.exec(select(Lead).where(Lead.business_id == bid)).all()}
        assert stages == {"заявка 1": "visited", "заявка 2": "booked"}
    text = page(settings, rt, "customgoods")
    assert "Заказал" in text and "Заказ выполнен" in text and "заявок стали заказом" in text and "заказов выполнено" in text
    for word in BOOKING_WORDS:
        assert word not in text, word


def test_a_taxi_request_is_moved_by_hand_and_the_page_says_so(engine, settings, rt):
    company("taxi")
    text = page(settings, rt, "taxi")
    assert "Договорились" in text and "Выполнено" in text and "отметьте сами" in text
    assert "Этапы двигает ИИ сам" not in text
    for word in BOOKING_WORDS:
        assert word not in text, word


def test_a_clinic_s_funnel_is_as_it_was(engine, settings, rt):
    company("dental")
    text = page(settings, rt, "dental")
    assert "Записан" in text and "заявок стали записью" in text and "записей дошли до визита" in text
    assert "Этапы двигает ИИ сам" in text and "заказ" not in text.lower().split("<main")[-1].split("</main>")[0]


def test_a_cafe_counts_orders_and_reservations(engine, settings, rt):
    company("restaurant")
    text = page(settings, rt, "restaurant")
    assert "Заказ или бронь" in text and "заявок стали заказом или бронью" in text
    for word in ("Записан", "до визита", "Пришёл"):
        assert word not in text, word


@pytest.mark.parametrize("niche", sorted(all_packs()))
def test_every_sphere_has_its_words(niche):
    w = funnel.words(get_pack(niche))
    assert all((w.booked, w.visited, w.booked_share, w.visited_share, w.how, w.request))
    if not get_pack(niche).has("booking"):
        assert not any(word in " ".join((w.booked, w.visited, w.booked_share, w.visited_share, w.how)) for word in BOOKING_WORDS)
