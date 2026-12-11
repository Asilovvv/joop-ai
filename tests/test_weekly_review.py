"""«Разбор недели» (joop/weekly_review.py): the week's dialogues where the AI answered and the customer left with
nothing; the owner teaches the AI from one or marks it fine."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, weekly_review
from joop.agent.engine import ERROR_REPLY
from joop.models import Booking, Business, Conversation, Faq, Message
from joop.presets import create_business
from joop.scheduler import weekly_report_text
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of, login


def _dialogue(business_id: int, chat: str, lines: list[tuple[str, str]], ago: timedelta, channel: str = "telegram",
              name: str = "Айбек") -> int:
    """A dialogue whose last message was `ago` before NOW_UTC, a minute between messages."""
    with db.new_session() as s:
        last = NOW_UTC - ago
        conv = Conversation(business_id=business_id, channel=channel, chat_id=chat, customer_name=name,
                            last_message_at=last, created_at=last - timedelta(minutes=len(lines)))
        s.add(conv)
        s.flush()
        for i, (role, text) in enumerate(lines):
            s.add(Message(business_id=business_id, conversation_id=conv.id, role=role, text=text,
                          created_at=last - timedelta(minutes=len(lines) - 1 - i)))
        s.commit()
        return conv.id


ASKED = [("customer", "Сколько стоит отбеливание зубов?"), ("ai", "Отбеливание — от 5 000 сом. Записать вас на консультацию?")]


def test_only_the_week_s_quiet_dialogues_without_a_result_are_shown(business):
    shown = _dialogue(business.id, "a", ASKED, timedelta(hours=5))
    booked = _dialogue(business.id, "b", ASKED, timedelta(hours=5))
    with db.new_session() as s:
        s.add(Booking(business_id=business.id, conversation_id=booked, start=NOW_UTC + timedelta(days=1), customer_name="Айбек",
                      customer_phone="+996555123456", channel="telegram"))
        s.commit()
    _dialogue(business.id, "c", ASKED + [("customer", "А можно в субботу?")], timedelta(hours=5))  # someone owes an answer
    _dialogue(business.id, "d", ASKED, timedelta(hours=5), channel="console")  # the owner's test chat
    _dialogue(business.id, "e", ASKED[:1] + [("staff", "Здравствуйте, 5 000 сом."), ASKED[1]], timedelta(hours=5))  # a person answered
    _dialogue(business.id, "f", ASKED, timedelta(hours=1))  # still in progress
    _dialogue(business.id, "g", ASKED, timedelta(days=8))  # last week's
    _dialogue(business.id, "h", ASKED[:1] + [("ai", ERROR_REPLY)], timedelta(hours=5))  # the model failed: an outage
    _dialogue(business.id, "i", [("customer", "ок"), ("ai", "Хорошо!")], timedelta(hours=5))  # no question in it
    with db.new_session() as s:
        items = weekly_review.pending(s, s.get(Business, business.id), NOW_UTC)
    assert [i.conversation_id for i in items] == [shown]
    item = items[0]
    assert item.question == "Сколько стоит отбеливание зубов?" and item.lines == ASKED and item.customer == "Айбек"
    assert not item.kyrgyz


def test_the_owner_teaches_the_ai_from_a_dialogue_or_marks_it_fine(business, settings, rt):
    first = _dialogue(business.id, "a", ASKED, timedelta(hours=5))
    ky = _dialogue(business.id, "k", [("customer", "Тиш агартуу канча турат?"), ("ai", "5 000 сомдон баштап.")],
                   timedelta(hours=6), name="")
    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)
        page = c.get("/panel/faq").text
        assert "Разбор недели" in page and "Отбеливание — от 5 000 сом. Записать вас на консультацию?" in page
        assert f'action="/panel/faq/review/{first}"' in page and 'value="Тиш агартуу канча турат?"' in page
        assert 'href="/panel/conversations/%d"' % first in page
        token = csrf_of(page)
        assert c.post(f"/panel/faq/review/{first}", data={"question": "Сколько стоит отбеливание?", "answer": "",
                                                          "action": "teach", "csrf": token},
                      follow_redirects=False).status_code == 303
        with db.new_session() as s:  # nothing saved without an answer
            assert s.get(Conversation, first).ai_checked_at is None
        r = c.post(f"/panel/faq/review/{first}", data={
            "question": "Сколько стоит отбеливание?", "answer": "Отбеливание Opalescence — 7 000 сом, занимает час.",
            "action": "teach", "csrf": token}, follow_redirects=True)
        assert "Ответ добавлен в частые вопросы" in r.text
        r = c.post(f"/panel/faq/review/{ky}", data={"question": "", "answer": "", "action": "ok", "csrf": token},
                   follow_redirects=True)
        assert "Отмечено: здесь ИИ ответил верно." in r.text and "Разбор недели" not in r.text  # both read: the list is empty
        assert c.post(f"/panel/faq/review/{first}", data={"action": "ok"}, follow_redirects=False).status_code == 403  # no token
    with db.new_session() as s:
        faq = s.exec(select(Faq).where(Faq.business_id == business.id, Faq.question == "Сколько стоит отбеливание?")).one()
        assert faq.answer == "Отбеливание Opalescence — 7 000 сом, занимает час."
        assert s.get(Conversation, first).ai_checked_at == NOW_UTC and s.get(Conversation, ky).ai_checked_at == NOW_UTC
        assert s.exec(select(Faq).where(Faq.business_id == business.id, Faq.answer == "")).all() == []


def test_another_business_s_dialogue_cannot_be_marked(business, settings, rt):
    with db.new_session() as s:
        other = create_business(s, slug="other", name="Другая", password="other-pass-1", niche="dental", demo=True, now_utc=NOW_UTC)
        s.commit()
        other_id = other.id
    theirs = _dialogue(other_id, "x", ASKED, timedelta(hours=5))
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = login(c)
        r = c.post(f"/panel/faq/review/{theirs}", data={"action": "ok", "csrf": token})
        assert r.status_code == 404
    with db.new_session() as s:
        assert s.get(Conversation, theirs).ai_checked_at is None


def test_the_monday_report_points_to_the_review(business):
    _dialogue(business.id, "a", ASKED, timedelta(hours=5))
    with db.new_session() as s:
        report = weekly_report_text(s, s.get(Business, business.id), NOW_UTC)
    assert "Разбор недели: 1 диалог, где ИИ ответил, а клиент ушёл без результата" in report


def test_the_question_is_the_one_the_customer_came_with_not_a_goodbye(business):
    _dialogue(business.id, "q", [("customer", "Здравствуйте"), ("customer", "Сколько стоит чистка и сколько длится?"),
                                 ("ai", "Чистка — 2 500 сом, около часа. Записать вас?"), ("customer", "Подумаю, спасибо"),
                                 ("ai", "Хорошо! Пишите, когда будет удобно.")], timedelta(hours=4))
    _dialogue(business.id, "r", [("customer", "Нужна консультация ортодонта"), ("ai", "Консультация — 1 000 сом. Записать вас?"),
                                 ("customer", "Позже напишу")], timedelta(hours=30))
    _dialogue(business.id, "r2", [("customer", "Нужна консультация хирурга"), ("ai", "Консультация — 1 500 сом."),
                                  ("customer", "Позже напишу"), ("ai", "Хорошо!")], timedelta(hours=40))
    with db.new_session() as s:
        items = weekly_review.pending(s, s.get(Business, business.id), NOW_UTC)
    assert [i.question for i in items] == ["Сколько стоит чистка и сколько длится?", "Нужна консультация хирурга"]

