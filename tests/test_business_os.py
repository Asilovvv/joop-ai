"""Business OS: bookings, requests and orders become deals there, against a fake Business OS API (joop/business_os.py)."""

import dataclasses
import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import business_os, db
from joop.models import Booking, Business, Lead
from joop.scheduler import run_due_jobs
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_crm import seed
from .test_web import client, csrf_of, login  # noqa: F401  (client is a fixture)

KEY = "bos_0123456789_" + "k" * 43
BASE = "https://os.example.kg"


class FakeBos:
    def __init__(self):
        self.events, self.seen = [], []
        self.deals: dict[str, str] = {}  # eventId -> deal id: a repeated eventId gets the same deal, as in Business OS
        self.fail: dict[str, int] = {}  # deal title -> status to answer

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if request.headers.get("authorization") != f"Bearer {KEY}":
            return httpx.Response(401, json={"code": "invalid_api_key", "detail": "The API key is not valid."})
        path = request.url.path
        if path == "/api/v1/inbound/connection" and request.method == "GET":
            return httpx.Response(200, json={"organization": "Ак-Тиш", "currency": "KGS", "timezone": "Asia/Bishkek",
                                             "key": "Joop AI"})
        if path == "/api/v1/inbound/events" and request.method == "POST":
            event = json.loads(request.content)
            title = (event.get("deal") or {}).get("title", "")
            if title in self.fail:
                return httpx.Response(self.fail[title], json={"code": "validation_failed", "detail": "Invalid event."})
            if event["eventId"] in self.deals:
                return httpx.Response(200, json={"status": "duplicate", "dealId": self.deals[event["eventId"]]})
            self.events.append(event)
            self.deals[event["eventId"]] = str(uuid.uuid4())
            return httpx.Response(201, json={"status": "created", "dealId": self.deals[event["eventId"]]})
        return httpx.Response(404)


@pytest.fixture
def bos(business, rt):
    fake = FakeBos()
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.bos_key = KEY
        s.add(b)
        s.commit()
    rt.business_os = lambda b: business_os.BosClient(httpx.Client(transport=httpx.MockTransport(fake.handler)), BASE,
                                                     b.bos_key) if b.bos_key else None
    return fake


def test_events_with_contact_amount_and_note_once(business, rt, bos):
    seed(business.id)
    with db.new_session() as s:
        report = run_due_jobs(s, rt, s.get(Business, business.id), NOW_UTC)
        s.commit()
    assert report["business_os"] == {"sent": 3, "skipped": 0}
    booking, handoff, order = bos.events
    assert [e["type"] for e in bos.events] == ["booking.created", "lead.created", "order.created"]
    assert {e["source"] for e in bos.events} == {"joop"}
    assert booking["eventId"] == f"{business.slug}:booking:1" and booking["channel"] == "Telegram"
    assert booking["contact"] == {"name": "Айбек", "phone": "+996555123456"}
    assert booking["deal"]["title"].startswith("Запись: Чистка зубов — ") and booking["deal"]["amount"] is None
    assert "Предоплата: 500 сом" in booking["note"] and "Доктор Асель" in booking["note"]
    assert handoff["deal"]["title"] == "Вопрос администратору: Жалоба на мастера" and handoff["channel"] == "WhatsApp"
    assert handoff["contact"] == {"name": "Нургуль"}  # no phone: none is sent
    assert "note" not in handoff  # its title and channel were all there was to say
    assert not any("Канал:" in e.get("note", "") for e in bos.events)  # Business OS shows the channel itself
    assert order["deal"] == {"title": "Заказ №1", "amount": 2500, "currency": "KGS"}
    assert "Лагман × 2" in order["note"] and "Доставка: Ахунбаева 1" in order["note"]
    with db.new_session() as s:
        assert s.exec(select(Booking.bos_id).where(Booking.source == "ai")).one() == bos.deals[booking["eventId"]]
        assert s.exec(select(Booking.crm_id).where(Booking.source == "ai")).one() == ""  # amoCRM is a separate thing
        b = s.get(Business, business.id)
        assert b.bos_synced_at == NOW_UTC and b.bos_error == ""
        assert business_os.push_due(s, rt.business_os(b), b, NOW_UTC) == {}  # nothing twice


def test_a_rejected_item_is_skipped_and_a_bad_key_stops(business, rt, bos):
    seed(business.id)
    bos.fail["Вопрос администратору: Жалоба на мастера"] = 400
    with db.new_session() as s:
        b = s.get(Business, business.id)
        assert business_os.push_due(s, rt.business_os(b), b, NOW_UTC) == {"sent": 2, "skipped": 1}
        assert s.exec(select(Lead.bos_id).where(Lead.kind == "handoff")).one() == "-"
        assert "не принял одну сделку (400" in b.bos_error
        s.commit()
    with db.new_session() as s:
        s.add(Lead(business_id=business.id, kind="lead", summary="Новый", created_at=NOW_UTC))
        b = s.get(Business, business.id)
        b.bos_key = "bos_revoked"
        s.commit()
    with db.new_session() as s:
        b = s.get(Business, business.id)
        assert business_os.push_due(s, rt.business_os(b), b, NOW_UTC) == {}
        assert "не принимает ключ" in b.bos_error
        assert s.exec(select(Lead.bos_id).where(Lead.summary == "Новый")).one() == ""  # tried again next time


def test_a_lost_answer_does_not_make_a_second_deal(business, rt, bos):
    """The event id is stable: a second delivery of the same item gets the deal Business OS already made."""
    seed(business.id)
    with db.new_session() as s:
        b = s.get(Business, business.id)
        business_os.push_due(s, rt.business_os(b), b, NOW_UTC)
        s.rollback()  # as if Joop crashed before saving which deal each item became
    with db.new_session() as s:
        b = s.get(Business, business.id)
        assert business_os.push_due(s, rt.business_os(b), b, NOW_UTC) == {"sent": 3, "skipped": 0}
        s.commit()
    assert len(bos.events) == 3 and len(bos.seen) == 6


def test_panel_connect_checks_the_key(client, settings, business, rt):  # noqa: F811
    fake = FakeBos()
    rt.http = httpx.Client(transport=httpx.MockTransport(fake.handler))
    login(client)
    page = client.get("/panel/channels").text
    assert "Подключить Business OS" not in page  # not offered while the server has no Business OS address
    form = {"csrf": csrf_of(page), "key": KEY, "action": "connect"}
    assert "Business OS пока не подключён" in client.post("/panel/business-os", data=form).text
    assert not fake.seen

    with TestClient(create_app(dataclasses.replace(settings, business_os_url=BASE), rt, init=False)) as panel:
        login(panel)
        page = panel.get("/panel/channels").text
        assert "Подключить Business OS" in page and "«Настройки → Интеграции»" in page
        form = {"csrf": csrf_of(page), "key": "bos_wrong", "action": "connect"}
        assert "Business OS не принял ключ (401)" in panel.post("/panel/business-os", data=form).text
        page = panel.post("/panel/business-os", data={**form, "key": KEY}).text
        assert "Business OS подключён: Ак-Тиш" in page and "оставьте пустым, чтобы не менять" in page and KEY not in page
        assert fake.seen[-1].url == httpx.URL(BASE + "/api/v1/inbound/connection")  # only the server's address
        with db.new_session() as s:
            b = s.get(Business, business.id)
            assert (b.bos_key, b.bos_company) == (KEY, "Ак-Тиш")
        assert "Business OS отключён" in panel.post("/panel/business-os", data={**form, "action": "disconnect"}).text
    with db.new_session() as s:
        assert s.get(Business, business.id).bos_key == ""
