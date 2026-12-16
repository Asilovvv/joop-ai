"""Broadcast groups by visits only where customers book a time (sweep of 16 Dec).

A repair shop, an events agency, a tour operator or a flower shop was offered «Были у нас», «Давно не были», «Были на
услуге» and «Писали, но не записались». The groups read bookings, and these spheres have none: a request without a
time is a lead. The first three were always empty, and «не записались» was everyone who wrote, those who ordered too."""

from fastapi.testclient import TestClient

from joop import broadcasts, db
from joop.models import Conversation
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of

VISIT_GROUPS = ("Были у нас", "Давно не были", "Были на услуге", "Писали, но не записались")


def _company(niche: str) -> int:
    with db.new_session() as s:
        b = create_business(s, slug=f"g-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        s.add(Conversation(business_id=b.id, channel="telegram", chat_id="501", customer_name="Айбек", last_customer_at=NOW_UTC))
        s.commit()
        return b.id


def _panel(c, niche: str) -> str:
    c.cookies.clear()
    c.post("/login", data={"slug": f"g-{niche}", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
    return c.get("/panel/broadcasts").text


def test_spheres_without_bookings_get_everyone_and_no_groups_by_visits(engine, settings, rt):
    for niche in ("repair", "florist", "events", "tours", "beauty"):
        _company(niche)
    with TestClient(create_app(settings, rt, init=False)) as c:
        for niche in ("repair", "florist", "events", "tours"):
            page = _panel(c, niche)
            assert "Все, кто писал" in page and not any(g in page for g in VISIT_GROUPS), niche
            form = {"text": "Скидка 10% до пятницы", "text_ky": "", "segment": "no_booking", "days": "60", "service": "",
                    "action": "send", "csrf": csrf_of(page)}
            assert "Выберите группу клиентов." in c.post("/panel/broadcasts", data=form).text, niche
        page = _panel(c, "beauty")
        assert all(g in page for g in VISIT_GROUPS)  # a salon books visits: its groups stay
    assert list(broadcasts.segments_for(False)) == ["all"]
