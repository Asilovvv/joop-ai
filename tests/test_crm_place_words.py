"""A café's or a karaoke's request reaches the CRM once named: «Заявка на бронь: …», not «Заявка на запись: Заявка на
бронь: …» (the second review of 16 Dec, after #466: the AI's summary opens «Заявка на бронь» since then, and the CRM's
title in front of it was still «Заявка на запись»). Its bookings are «Бронь» there too; a salon's words are as before.
amoCRM and Business OS send the same entries (crm.entries)."""

from datetime import datetime, timedelta

from sqlmodel import select

from joop import crm, db
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Booking, Business, Staff
from joop.presets import create_business

from .conftest import NOW_UTC, FakeLLM


def _entries(niche: str, service: str) -> list:
    with db.new_session() as s:
        b = create_business(s, slug=f"crm-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True,
                            now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        bid = b.id
    llm = FakeLLM([AgentReply("Передала администратору.", booking={
        "slot_id": None, "name": "Айбек", "phone": "0555 123 456", "service": service, "preferred_time": "суббота 19:00"})])
    with db.new_session() as s:
        handle_incoming(s, s.get(Business, bid), IncomingMessage("telegram", "c1", "text", f"{service}, Айбек 0555 123 456",
                                                                 "Айбек", "x1"), lambda: llm, NOW_UTC)
        staff = s.exec(select(Staff).where(Staff.business_id == bid)).first()
        s.add(Booking(business_id=bid, staff_id=staff.id, staff_name=staff.name, start=datetime(2026, 11, 7, 19),
                      customer_name="Айбек", customer_phone="+996555123456", channel="telegram", source="ai",
                      service=service, status="cancelled", created_at=NOW_UTC))
        s.commit()
    with db.new_session() as s:
        return crm.entries(s, s.get(Business, bid), NOW_UTC + timedelta(minutes=1), "https://joop.test")


def test_a_cafes_request_and_booking_are_named_once_and_as_a_reservation(engine):
    found = {e.kind: e for e in _entries("restaurant", "ужин на 6")}
    assert found["lead"].title.startswith("Заявка на бронь: ужин на 6") and "на запись" not in found["lead"].note
    assert found["booking"].title.startswith("Бронь: ужин на 6 — Сб 07.11 19:00")
    assert found["booking"].note.startswith("Бронь через ИИ: ужин на 6") and "Бронь уже отменена." in found["booking"].note


def test_a_salons_words_are_as_before(engine):
    found = {e.kind: e for e in _entries("beauty", "маникюр")}
    assert found["lead"].title.startswith("Заявка на запись: маникюр") and found["lead"].title.count("Заявка") == 1
    assert found["booking"].title.startswith("Запись: маникюр — ") and "Запись уже отменена." in found["booking"].note
