"""The summary's lists say which items came from a test chat (independent review of 9 Dec, finding 6).

«Новые заявки» on /panel listed the owner's test requests beside real ones, with no mark, and a staff test chat
on Telegram (Conversation.staff_test) showed its bookings as «Telegram». The counters already leave tests out
(joop/stats.py); the lists keep them visible, as the test chat promises, but marked «Тест».
"""

import re
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import Booking, Conversation, Lead
from joop.stats import made_in_test
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import login

CHATS = (("real", "telegram", False), ("panel", "console", False), ("owner", "telegram", True))


def seed(business_id: int) -> None:
    start = (NOW_UTC + timedelta(hours=6) + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    with db.new_session() as s:
        for i, (who, channel, staff_test) in enumerate(CHATS):
            conv = Conversation(business_id=business_id, channel=channel, chat_id=f"c-{who}", staff_test=staff_test,
                                created_at=NOW_UTC)
            s.add(conv)
            s.flush()
            s.add(Lead(business_id=business_id, conversation_id=conv.id, kind="request", channel=channel,
                       summary=f"Заявка-{who}", created_at=NOW_UTC))
            s.add(Booking(business_id=business_id, conversation_id=conv.id, start=start + timedelta(hours=i), source="ai",
                          channel=channel, service="Чистка", customer_name=f"Клиент-{who}",
                          customer_phone="+996555123456", created_at=NOW_UTC))
        s.commit()


def item_with(html: str, words: str) -> str:
    """The one list item of the page that holds these words."""
    (item,) = [m for m in re.findall(r'<div class="item">.*?</div>\s*</div>\s*(?:<span[^>]*>[^<]*</span>\s*)*</div>', html, re.S)
               if words in m]
    return item


def test_summary_marks_test_requests_and_bookings(settings, rt, business):
    seed(business.id)
    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)
        html = c.get("/panel").text
    for who, _, _ in CHATS:
        tested = who != "real"
        for words in (f"Заявка-{who}", f"Клиент-{who}"):
            assert ("Тест" in item_with(html, words)) is tested, (words, item_with(html, words))


def test_made_in_test_covers_every_kind_of_test_chat(engine, business):
    seed(business.id)
    with db.new_session() as s:
        leads = s.exec(select(Lead).where(Lead.business_id == business.id)).all()
        marked = made_in_test(s, business.id, leads)
        assert {lead.summary for lead in leads if lead.id in marked} == {"Заявка-panel", "Заявка-owner"}
        assert made_in_test(s, business.id, []) == set()


def test_requests_page_marks_a_staff_test_on_telegram(settings, rt, business):
    seed(business.id)
    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)
        html = c.get("/panel/leads").text
    rows = {who: next(m for m in re.findall(r'<div class="main">.*?</div>\s*</div>', html, re.S) if f"Заявка-{who}" in m)
            for who, _, _ in CHATS}
    assert "Telegram" in rows["real"] and "Тест" not in rows["real"]
    assert "Тест" in rows["owner"] and "Telegram" not in rows["owner"]  # the owner testing his own bot
    assert "Тест" in rows["panel"]
