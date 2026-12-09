"""Event agencies (joop/niches/events): a host or a band on a date is a request the manager confirms; a whole
celebration with several services is a request with the answers the manager needs to price it."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Business, Lead, Staff
from joop.niches import get_pack, picker_packs
from joop.presets import create_business
from joop.web.app import MORE, create_app, nav_for, nav_groups, nav_more
from joop.web.menu import action_label, people_title

from .conftest import NOW_UTC, FakeLLM
from .test_web import csrf_of

def agency():
    with db.new_session() as s:
        b = create_business(s, slug="toi", name="Той Агентство", password="toi-pass-123", niche="events", demo=True, now_utc=NOW_UTC)
        b.example_ok = True  # its prices and hosts are its own (they equal the example)
        s.commit()
        return b, {r.name: r.id for r in s.exec(select(Staff).where(Staff.business_id == b.id)).all()}


def ask(host, when="20 сентября", name="Айгерим", phone="0555121919"):
    return AgentReply("Записала заявку, менеджер подтвердит дату.",
                      booking={"slot_id": None, "service": f"{host}, той", "preferred_time": when, "name": name, "phone": phone})


def say(business_id, text, llm, ext, chat="e1"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage("telegram", chat, "text", text, "", ext), lambda: llm, NOW_UTC)
        s.commit()
        return out


def test_the_pack_books_a_host_for_a_date_and_takes_requests():
    pack = get_pack("events")
    assert picker_packs()["events"].label == "Организация тоев и мероприятий: ведущие, музыка, декор"
    assert pack.outcomes == {"request", "lead", "handoff"} and not pack.has("stay") and not pack.has("booking")
    assert pack.lead_label == "Заявка на мероприятие" and "бюджет" in pack.lead_fields
    assert action_label(pack, "ru") == "Оставить заявку" and people_title(pack, "ky") == "Алып баруучулар жана артисттер"


def test_a_host_on_a_date_is_a_request_with_who_and_when(engine):
    b, _ = agency()
    llm = FakeLLM([ask("Ведущий Азамат")])
    out = say(b.id, "Азамат свободен на 20 сентября? Той. Айгерим, 0555 121 919", llm, "e1")
    assert out.request_id
    system = llm.calls[0]["system"]
    assert "Ведущий Азамат" in system and "booking со slot_id = null" in system and "Залы (" not in system
    with db.new_session() as s:
        lead = s.get(Lead, out.request_id)
        assert lead.kind == "request" and "Ведущий Азамат, той" in lead.summary and "20 сентября" in lead.summary


def test_a_new_agency_gets_dates_requests_and_its_hosts(settings, rt, engine):
    b, _ = agency()
    keys = {k for _, k, _ in nav_for(b)}
    groups = dict(nav_groups(nav_for(b), nav_more(b)))
    main = {k for title, entries in groups.items() if title != MORE for _, k, _ in entries}
    assert {"leads", "staff", "services"} <= main and not {"orders", "slots", "jobs", "stays"} & keys
    assert not {"bookings", "followups", "cash"} & keys  # requests, not visits: «Записи» would stay empty (test_request_only.py)
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert 'value="events"' in c.get("/signup").text
        c.post("/login", data={"slug": "toi", "password": "toi-pass-123", "csrf": csrf_of(c.get("/login").text)})
        assert "Ведущий Азамат" in c.get("/panel/staff").text and "от 30 000 за вечер" in c.get("/panel/services").text
        assert "цены, сроки, заявка.</div>" in c.get("/c/toi").text
