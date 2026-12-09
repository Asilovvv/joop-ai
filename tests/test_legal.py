"""Lawyers, notaries and accountants (joop/niches/legal): a consultation is a booking with a topic in two or three
words, monthly accounting is a request with what the accountant needs, and no advice, tax rate or state fee is
given in the chat."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Booking, Business, Lead, Slot, Staff
from joop.niches import get_pack, picker_packs
from joop.presets import create_business
from joop.web.app import MORE, create_app, nav_for, nav_groups, nav_more
from joop.web.menu import action_label, people_title

from .conftest import NOW_UTC, FakeLLM
from .test_web import csrf_of


def firm():
    with db.new_session() as s:
        b = create_business(s, slug="pravo", name="Право", password="pravo-pass-12", niche="legal", demo=True, now_utc=NOW_UTC)
        b.example_ok = True  # its prices and specialists are its own (they equal the example)
        s.commit()
        return b


def say(business_id, text, llm, ext, chat="l1"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage("telegram", chat, "text", text, "", ext), lambda: llm, NOW_UTC)
        s.commit()
        return out


def test_the_pack_books_consultations_and_takes_accounting_requests():
    pack = get_pack("legal")
    assert picker_packs()["legal"].label == "Юристы, нотариусы и бухгалтеры"
    assert pack.outcomes == {"booking", "request", "lead", "handoff"}
    assert pack.lead_label == "Заявка на бухгалтерское сопровождение" and "налоговый режим" in pack.lead_fields
    assert action_label(pack, "ru") == "Записаться" and people_title(pack, "ky") == "Адистер"
    assert any("советов не давай" in r for r in pack.rules) and any("ИНН" in r for r in pack.rules)
    assert pack.examples() == ("Сколько стоит консультация юриста?", "ЖЧК каттоо канча турат?")


def test_a_consultation_is_booked_with_its_topic_and_the_rules_reach_the_ai(engine):
    b = firm()
    with db.new_session() as s:
        slot = s.exec(select(Slot).join(Staff).where(Staff.business_id == b.id, Staff.name == "Адвокат Эрлан")
                      .order_by(Slot.start)).first()
    llm = FakeLLM([AgentReply("Записала к адвокату Эрлану.", booking={
        "slot_id": slot.id, "name": "Азамат", "phone": "0555141516", "service": "трудовой спор",
        "preferred_time": "", "party_size": 0})])
    out = say(b.id, "Трудовой спор. Азамат, 0555 141 516", llm, "l1")
    with db.new_session() as s:
        booking = s.get(Booking, out.booking_id)
        assert (booking.service, booking.staff_name) == ("трудовой спор", "Адвокат Эрлан")
    system = llm.calls[0]["system"]
    assert "Юридических, налоговых и бухгалтерских советов не давай" in system
    assert "Номер паспорта, ИНН, номера счетов, сканы и фото документов в чате не проси" in system
    assert "Нотариальное заверение копий и доверенностей" in system and "по тарифу" in system


def test_monthly_accounting_is_a_request_with_the_answers(engine):
    b = firm()
    llm = FakeLLM([AgentReply("Записала заявку, бухгалтер свяжется.", lead={
        "name": "Бакыт", "phone": "0555202122", "details": "ОсОО, единый налог, 6 сотрудников, 80 операций, учёт и кадры"})])
    out = say(b.id, "Бухгалтер на постоянку для ОсОО. Бакыт, 0555 202 122", llm, "l2")
    with db.new_session() as s:
        lead = s.get(Lead, out.qualified_lead_id)
        assert lead.summary.startswith("Заявка на бухгалтерское сопровождение") and "6 сотрудников" in lead.details
    assert "форма бизнеса (ИП или ОсОО), налоговый режим" in llm.calls[0]["system"]


def test_a_new_firm_gets_bookings_and_requests_and_no_shop_sections(settings, rt, engine):
    b = firm()
    keys = {k for _, k, _ in nav_for(b)}
    groups = dict(nav_groups(nav_for(b), nav_more(b)))
    main = {k for title, entries in groups.items() if title != MORE for _, k, _ in entries}
    assert {"bookings", "slots", "staff", "leads", "services"} <= main and not {"orders", "stays", "jobs"} & keys
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert 'value="legal"' in c.get("/signup").text
        c.post("/login", data={"slug": "pravo", "password": "pravo-pass-12", "csrf": csrf_of(c.get("/login").text)})
        assert "Адвокат Эрлан" in c.get("/panel/staff").text and "по тарифу" in c.get("/panel/services").text
        c.post("/panel/menu", data={"enabled": "1", "chat_url": "", "csrf": csrf_of(c.get("/panel/menu").text)})
        page = c.get("/m/pravo").text
        assert ">Записаться</a>" in page and 'class="qty"' not in page and "по тарифу" in page
        assert "Напишите ваш вопрос: цены, свободное время, запись.</div>" in c.get("/c/pravo").text
