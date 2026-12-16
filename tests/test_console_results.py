"""The founder console's «Сообщений / результатов за 30 дн.» leaves the test chats out and counts stays (the second
independent review of 16 Dec, outside the reviewed PRs). An owner trying the AI in «Проверить ИИ» looked like a busy
customer, and a hotel whose AI booked rooms showed no results at all."""

import re
from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, try_chat
from joop.models import Booking, Business, Conversation, Lead, Message, Staff, Stay
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_saas import owner_login, saas_settings  # noqa: F401  (fixtures)


def test_the_console_counts_real_messages_and_results_with_stays(saas_settings, rt, engine):  # noqa: F811
    with db.new_session() as s:
        b = create_business(s, slug="uyut", name="Гостевой дом Уют", password="pass-12345", niche="hotel", demo=True,
                            now_utc=NOW_UTC)
        room = s.exec(select(Staff).where(Staff.business_id == b.id)).first()
        real = Conversation(business_id=b.id, channel="telegram", chat_id="1001", customer_name="Айбек", last_customer_at=NOW_UTC)
        test = Conversation(business_id=b.id, channel="console", chat_id=try_chat.CHAT_ID, customer_name="Тест",
                            last_customer_at=NOW_UTC)
        s.add_all([real, test])
        s.flush()
        for conv in (real, test):
            s.add(Message(business_id=b.id, conversation_id=conv.id, role="customer", text="Номер на двоих?", created_at=NOW_UTC))
            s.add(Message(business_id=b.id, conversation_id=conv.id, role="ai", text="Есть.", created_at=NOW_UTC))
            s.add(Stay(business_id=b.id, staff_id=room.id, room_name=room.name, check_in=date(2026, 11, 20),
                       check_out=date(2026, 11, 22), conversation_id=conv.id, channel=conv.channel, created_at=NOW_UTC))
        s.add(Booking(business_id=b.id, conversation_id=test.id, start=NOW_UTC + timedelta(days=1), channel="console",
                      created_at=NOW_UTC))
        s.commit()
    rt.settings = saas_settings
    with TestClient(create_app(saas_settings, rt)) as c:
        owner_login(c)
        home = c.get("/owner").text
    row = home[home.index("Гостевой дом Уют"):][:1500]
    assert '<td class="mono">2 / 1</td>' in row  # the real chat's two messages and its stay; the test chat's are left out


def test_a_failure_a_handoff_or_a_file_is_not_a_result(saas_settings, rt, engine):  # noqa: F811
    """The review of 16 Dec after #464: every Lead kind was added to «результатов», so a salon whose model failed three
    times showed «3 / 3», while the owner's own numbers (stats.activity) gave it none. A request and a qualified lead
    are results, as there."""
    with db.new_session() as s:
        b = create_business(s, slug="down", name="Салон Сбой", password="pass-12345", niche="beauty", demo=True,
                            now_utc=NOW_UTC)
        conv = Conversation(business_id=b.id, channel="telegram", chat_id="5005", last_customer_at=NOW_UTC)
        s.add(conv)
        s.flush()
        s.add(Message(business_id=b.id, conversation_id=conv.id, role="customer", text="Цена?", created_at=NOW_UTC))
        for kind in ("error", "error", "handoff", "media", "request", "lead"):
            s.add(Lead(business_id=b.id, conversation_id=conv.id, kind=kind, channel="telegram", summary=kind,
                       created_at=NOW_UTC))
        s.commit()
    rt.settings = saas_settings
    with TestClient(create_app(saas_settings, rt)) as c:
        owner_login(c)
        home = c.get("/owner").text
    row = home[home.index("Салон Сбой"):][:1500]
    assert re.search(r'<td class="mono">(\d+ / \d+)</td>', row).group(1) == "1 / 2"  # the request and the qualified lead
