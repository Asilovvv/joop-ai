"""A business whose customers only leave requests (an event agency, a repair shop, tours) books no visits: the panel, the
app and the staff's summaries speak of requests, and nothing waits for bookings that never come."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Business, Lead
from joop.web.app import create_app

from .conftest import NOW_UTC, FakeLLM
from .test_web import login


def _niche(business_id: int, niche: str) -> None:
    with db.new_session() as s:
        b = s.get(Business, business_id)
        b.niche = niche
        s.add(b)
        s.commit()


def _request(business_id: int, service: str, when: str, chat: str) -> str:
    reply = AgentReply("Передала заявку, менеджер перезвонит.",
                       booking={"slot_id": None, "name": "Айбек", "phone": "0555123456", "service": service,
                                "preferred_time": when, "party_size": 0})
    with db.new_session() as s:
        b = s.get(Business, business_id)
        handle_incoming(s, b, IncomingMessage("telegram", chat, "text", "Меня зовут Айбек, 0555 123 456", "", chat),
                        lambda: FakeLLM([reply]), NOW_UTC)
        s.commit()
        return s.exec(select(Lead.summary).where(Lead.business_id == business_id, Lead.kind == "request")
                      .order_by(Lead.id.desc())).first()


def test_panel_of_a_request_only_business_has_no_empty_booking_screens(business, rt, settings):
    _niche(business.id, "events")
    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)
        page = c.get("/panel").text
        assert 'href="/panel/bookings"' not in page and 'href="/panel/followups"' not in page  # no visits to list or rate
        assert 'href="/panel/staff"' in page and "Ведущие и артисты" in page  # the hosts the AI offers stay
        assert "Ближайшие записи" not in page and "Когда ИИ запишет клиента" not in page
        assert "заявок (перезвонить)" in page and "на запись (перезвонить)" not in page
        assert "Когда ИИ примет заявку, она появится здесь" in page
        assert "Заявки клиентов: перезвоните и подтвердите дату и цену" in c.get("/panel/leads").text
        settings_page = c.get("/panel/settings").text
        assert "Порядок работы с заявкой" in settings_page and "Порядок записи" not in settings_page
        assert "ИИ не предлагает запись" not in settings_page and "В эти дни ИИ говорит клиентам" in settings_page
        assert "кого предложить клиенту" in c.get("/panel/staff").text
        channels = c.get("/panel/channels")
        assert "Altegio" not in channels.text  # it keeps times to book: no use here
        r = c.post("/panel/altegio", data={"location_id": "12345", "csrf": login(c)}, follow_redirects=True)
        assert "клиенты не записываются на время" in r.text
        with db.new_session() as s:
            assert s.get(Business, business.id).altegio_location_id == 0


def test_a_clinic_keeps_its_bookings(business, rt, settings):
    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)
        page = c.get("/panel").text
        assert 'href="/panel/bookings"' in page and 'href="/panel/followups"' in page and "Ближайшие записи" in page
        assert "заявок на запись (перезвонить)" in page or "заявки на запись (перезвонить)" in page
        assert "Порядок записи" in c.get("/panel/settings").text and "Altegio" in c.get("/panel/channels").text


def test_staff_read_a_request_for_a_date_not_for_a_visit(business):
    assert _request(business.id, "чистка", "завтра в 10", "r1") == (
        "Заявка на запись: чистка, удобное время: завтра в 10. Перезвоните и подтвердите время.")
    _niche(business.id, "events")
    assert _request(business.id, "Ведущий Азамат, той", "15 июня", "r2") == (
        "Заявка: Ведущий Азамат, той, когда: 15 июня. Перезвоните и подтвердите.")


def test_the_app_shows_a_request_only_business_its_requests_not_bookings(business, rt, settings):
    from .test_mobile import sign_in

    from .test_mobile import auth

    _niche(business.id, "repair")
    with TestClient(create_app(settings, rt, init=False)) as c:
        data = sign_in(c).json()
        sections = data["sections"]
        assert sections["bookings"] is False and sections["today"] is True and sections["cash"] is False
        figures = c.get("/api/mobile/ai-results", headers=auth(data["token"])).json()["figures"]
        assert "callbacks" in figures and "requests" not in figures and "bookings" not in figures
    _niche(business.id, "dental")
    with TestClient(create_app(settings, rt, init=False)) as c:
        data = sign_in(c).json()
        sections = data["sections"]
        assert sections["bookings"] is True and sections["today"] is True
        figures = c.get("/api/mobile/ai-results", headers=auth(data["token"])).json()["figures"]
        assert "requests" in figures and "callbacks" not in figures
    _niche(business.id, "shop")
    with TestClient(create_app(settings, rt, init=False)) as c:
        sections = sign_in(c).json()["sections"]
        assert sections["bookings"] is False and sections["today"] is True and sections["orders"] is True  # its home
