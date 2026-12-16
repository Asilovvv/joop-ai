"""Words that still did not fit the sphere after #456 and #466 (the second review of 16 Dec):

- a café's staff note for a request opened «Новая заявка на запись» above «Заявка на бронь: …»;
- a karaoke's overdue-deposit note (auto-cancel off, the default) said «запись … отмените запись в панели»;
- a karaoke's settings quoted the follow-up as «могу записать вас», while the message sent says «могу забронировать
  для вас», under «Предоплата за запись» and «Снимать запись…»;
- the launch step promised a shop and a hotel «новые записи и заявки» (Kyrgyz: «жаңы жазылуулар»), while their bot
  says «о новых заказах и заявках», «о новых бронях и заявках»;
- a café's Monday report counted «записей» and «заявок на запись»."""

import re
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import checklist_ky, db, deposits, dispatch, unfinished
from joop.agent.llm import AgentReply
from joop.models import Booking, Business, Conversation, Lead, Message
from joop.niches import get_pack
from joop.presets import create_business
from joop.scheduler import weekly_report_text
from joop.web.app import create_app
from joop.web.saas import checklist

from .conftest import NOW_UTC, FakeLLM
from .test_niches import make, say
from .test_web import csrf_of


def _company(s, niche: str, **extra) -> Business:
    b = create_business(s, slug=f"w-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
    b.example_ok = True
    for key, value in extra.items():
        setattr(b, key, value)
    s.add(b)
    s.flush()
    return b


def test_a_cafes_request_note_is_a_request_for_a_table(engine):
    wish = {"slot_id": None, "name": "Айгуль", "phone": "0700111222", "service": "банкет", "preferred_time": "суббота вечер"}
    for niche, head in (("restaurant", "Новая заявка на бронь"), ("beauty", "Новая заявка на запись")):
        out = say(make(niche), "Хотим в субботу вечером, Айгуль 0700111222", FakeLLM([AgentReply("Передала.", booking=wish)]),
                  f"c-{niche}")
        note = out.admin_notes[0]
        assert note.splitlines()[0].startswith(head), (niche, note)
        assert niche != "restaurant" or "на запись" not in note


def test_a_karaokes_overdue_deposit_note_says_bron(engine, rt, monkeypatch):
    notes: list[str] = []
    monkeypatch.setattr(dispatch, "notify_admins", lambda rt, b, texts, session=None: notes.extend(texts) or True)
    for niche in ("leisure", "beauty"):
        with db.new_session() as s:
            b = _company(s, niche, deposit_amount=500, deposit_details="MBank 0555 000 000", deposit_auto_cancel=False)
            conv = Conversation(business_id=b.id, channel="telegram", chat_id=f"7-{niche}", customer_name="Айбек",
                                last_customer_at=NOW_UTC)
            s.add(conv)
            s.flush()
            s.add(Booking(business_id=b.id, conversation_id=conv.id, start=datetime(2026, 11, 6, 12), staff_name="Комната 1",
                          customer_name="Айбек", customer_phone="+996555000111", channel="telegram",
                          deposit_status="awaiting", deposit_due=500, deposit_deadline=NOW_UTC + timedelta(hours=3)))
            s.commit()
            bid = b.id
        with db.new_session() as s:
            deposits.check_deadlines(s, rt, s.get(Business, bid), NOW_UTC + timedelta(hours=4))
            s.commit()
    karaoke, salon = notes
    assert "бронь Пт 06.11 12:00" in karaoke and "отмените бронь в панели" in karaoke and "запись" not in karaoke
    assert "запись Пт 06.11 12:00" in salon and "отмените запись в панели" in salon


def test_a_karaokes_settings_quote_the_message_it_sends(engine, settings, rt):
    with db.new_session() as s:
        _company(s, "leisure")
        _company(s, "beauty")
        s.commit()
    pages = {}
    with TestClient(create_app(settings, rt, init=False)) as c:
        for niche in ("leisure", "beauty"):
            c.cookies.clear()
            c.post("/login", data={"slug": f"w-{niche}", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
            pages[niche] = c.get("/panel/settings").text
    with db.new_session() as s:
        b = s.exec(select(Business).where(Business.slug == "w-leisure")).one()
        conv = Conversation(business_id=b.id, channel="telegram", chat_id="77", last_customer_at=NOW_UTC)
        s.add(conv)
        s.flush()
        sent = unfinished._text(s, b, conv, datetime(2026, 11, 5, 10, 0))
    quoted = re.search(r"ИИ один раз напишет: «([^»]+)»", pages["leisure"]).group(1)
    assert quoted.split(":")[0] == sent.split(":")[0] == "Если удобно, могу забронировать для вас"
    for words in ("<h2>Подтверждение брони</h2>", "<h2>Предоплата за бронь</h2>", "Снимать бронь, если предоплата",
                  "тем, кто забронировал", "до брони (до 12)"):
        assert words in pages["leisure"], words
    for words in ("<h2>Подтверждение записи</h2>", "<h2>Предоплата за запись</h2>", "Снимать запись, если предоплата",
                  "«Если удобно, могу записать вас:", "Если визит раньше, чем через час с небольшим"):
        assert words in pages["beauty"], words


def test_the_launch_step_names_what_the_bot_will_send(engine):
    expected = {"water": ("новые заказы и заявки", "жаңы буйрутмалар жана өтүнмөлөр"),
                "hotel": ("новые брони и заявки", "жаңы брондоолор жана өтүнмөлөр"),
                "beauty": ("новые записи и заявки", "жаңы жазылуулар жана өтүнмөлөр"),
                "restaurant": ("новые заказы, брони и заявки", "жаңы буйрутмалар, брондоолор жана өтүнмөлөр")}
    for niche, (ru, ky) in expected.items():
        with db.new_session() as s:
            b = _company(s, niche, telegram_bot_token="123:TEST", telegram_bot_username=f"{niche}_bot")
            s.commit()
            steps = checklist(s, b, NOW_UTC)
            step = next(x for x in steps if x["key"] == "admin")
            assert f"и {ru} будут приходить вам" in step["hint"], (niche, step["hint"])
            step_ky = next(x for x in checklist_ky.kyrgyz(steps, b, get_pack(niche)) if x["key"] == "admin")
            assert f"ошондо {ky} сизге келип турат" in step_ky["hint"], (niche, step_ky["hint"])


def test_a_cafes_monday_report_counts_tables_and_requests_for_them(engine):
    with db.new_session() as s:
        b = _company(s, "restaurant")
        conv = Conversation(business_id=b.id, channel="telegram", chat_id="6006", last_customer_at=NOW_UTC)
        s.add(conv)
        s.flush()
        s.add(Message(business_id=b.id, conversation_id=conv.id, role="customer", text="Столик на субботу", created_at=NOW_UTC))
        s.add(Lead(business_id=b.id, conversation_id=conv.id, kind="request", channel="telegram",
                   summary="Заявка на бронь: ужин на 6", created_at=NOW_UTC))
        s.commit()
        text = weekly_report_text(s, b, NOW_UTC + timedelta(hours=1))
    line = next(x for x in text.splitlines() if x.startswith("Оформил"))
    assert "заявок на бронь 1" in line and "на запись" not in line
