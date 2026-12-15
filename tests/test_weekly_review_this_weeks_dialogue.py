"""«Разбор недели» judges this week's dialogue, not the chat's whole life (joop/weekly_review.py).

An independent review of #405 and #420 found that the page's sentence — «Диалоги за 7 дней, где ИИ ответил, а клиент
ушёл…» — was untrue for regulars and for Telegram's Start button:

- a chat the owner had read once was never shown again, whatever the customer asked later;
- a booking, an order or a request the chat ever had, and a person's reply however old, hid this week's dialogue;
- «/start» alone, with the greeting the code gives, counted as a question the AI lost, and so did «Здравствуйте»;
- a dialogue that opened with a greeting was filed under «Здравствуйте»;
- the same answer taught twice (a second tap, the app trying again after a slow answer) made two entries;
- a mailing to many old chats filled the newest dialogues looked at and left the week's real ones unread behind them.
"""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, weekly_review
from joop.agent.engine import handle_incoming
from joop.channels.base import IncomingMessage
from joop.models import Booking, Business, Conversation, Faq, Lead, Message
from joop.scheduler import weekly_report_text
from joop.web.app import create_app

from .conftest import NOW_UTC, FakeLLM
from .test_mobile import auth, sign_in
from .test_weekly_review import ASKED, _dialogue

HOURS_AGO = timedelta(hours=5)


def _pending(business, now=NOW_UTC):
    with db.new_session() as s:
        return weekly_review.pending(s, s.get(Business, business.id), now)


def _more(conv_id: int, business_id: int, lines: list[tuple[str, str]], last) -> None:
    """More messages in the same chat, a minute apart, the last of them at `last`."""
    with db.new_session() as s:
        for i, (role, text) in enumerate(lines):
            s.add(Message(business_id=business_id, conversation_id=conv_id, role=role, text=text,
                          created_at=last - timedelta(minutes=len(lines) - 1 - i)))
        conv = s.get(Conversation, conv_id)
        conv.last_message_at = last
        s.add(conv)
        s.commit()


def _read(business, conv_id: int, at) -> None:
    with db.new_session() as s:
        assert weekly_review.check(s, s.get(Business, business.id), conv_id, at)  # «Всё верно»
        s.commit()


BRACES = [("customer", "А брекеты ставите? Сколько стоят?"), ("ai", "Да, ставим. Цену уточнит администратор.")]


def test_a_chat_the_owner_read_is_shown_again_when_the_customer_comes_back(business):
    cid = _dialogue(business.id, "a", ASKED, HOURS_AGO)
    assert [i.conversation_id for i in _pending(business)] == [cid]
    _read(business, cid, NOW_UTC)
    assert _pending(business) == []

    # two days later a mailing reaches the chat: nothing new was asked, so there is nothing new to read
    later = NOW_UTC + timedelta(days=2)
    _more(cid, business.id, [("ai", "Акция недели: чистка −20%!")], later - HOURS_AGO)
    assert _pending(business, later) == []

    # then the same customer asks something else, is answered and leaves again: a new dialogue. Its lines are what was
    # written since the owner read the chat — the mailing too, the customer may be answering it — not what was read then
    _more(cid, business.id, BRACES, later - timedelta(hours=4))
    again = _pending(business, later)
    assert [(i.conversation_id, i.question) for i in again] == [(cid, "А брекеты ставите? Сколько стоят?")]
    assert again[0].lines == [("ai", "Акция недели: чистка −20%!"), ("customer", BRACES[0][1]), ("ai", BRACES[1][1])]
    _read(business, cid, later)
    assert _pending(business, later) == []


def test_what_came_of_the_chat_long_ago_does_not_hide_this_week_s_dialogue(business):
    """A regular: booked in spring, handed to a person once, answered by a person last year — and today asked the AI
    something and left with nothing."""
    booked = _dialogue(business.id, "b", [("customer", "Запишите на чистку"), ("ai", "Записала вас на 10:00.")], timedelta(days=200))
    handed = _dialogue(business.id, "h", [("customer", "Можно к вам с собакой?"), ("ai", "Передал вопрос администратору.")], timedelta(days=90))
    spoken = _dialogue(business.id, "s", [("customer", "Вы работаете в праздники?"), ("staff", "Да, с 10 до 16.")], timedelta(days=180))
    with db.new_session() as s:
        s.add(Booking(business_id=business.id, conversation_id=booked, start=NOW_UTC - timedelta(days=199), customer_name="Айбек",
                      customer_phone="+996555123456", channel="telegram", created_at=NOW_UTC - timedelta(days=200)))
        s.add(Lead(business_id=business.id, conversation_id=handed, kind="handoff", summary="С собакой?", status="done",
                   created_at=NOW_UTC - timedelta(days=90)))
        s.commit()
    asks = [("customer", "Здравствуйте, а отбеливание сколько стоит?"), ("ai", "Отбеливание — от 5 000 сом.")]
    for cid in (booked, handed, spoken):
        _more(cid, business.id, asks, NOW_UTC - HOURS_AGO)
    listed = _pending(business)
    assert sorted(i.conversation_id for i in listed) == sorted([booked, handed, spoken])
    assert all(i.lines == [("customer", asks[0][1]), ("ai", asks[1][1])] for i in listed)  # this week's lines, not spring's


def test_a_result_or_a_person_s_reply_this_week_still_takes_the_dialogue_off_the_list(business):
    booked = _dialogue(business.id, "b", ASKED, timedelta(days=2))
    spoken = _dialogue(business.id, "s", ASKED + [("staff", "Здравствуйте! Я администратор, подскажу.")], timedelta(days=2))
    with db.new_session() as s:
        s.add(Booking(business_id=business.id, conversation_id=booked, start=NOW_UTC + timedelta(days=1), customer_name="Айбек",
                      customer_phone="+996555123456", channel="telegram", created_at=NOW_UTC - timedelta(days=2)))
        s.commit()
    # both come back with one more question the AI answers: the visit is booked, the person is in the dialogue
    for cid in (booked, spoken):
        _more(cid, business.id, [("customer", "А парковка у вас есть?"), ("ai", "Да, перед входом.")], NOW_UTC - HOURS_AGO)
    assert _pending(business) == []


def test_the_start_button_and_a_bare_greeting_are_not_questions_the_ai_lost(business):
    greeting = "Здравствуйте! Я ИИ-администратор «Ак-Тиш». Чем помочь?"
    _dialogue(business.id, "start", [("customer", "/start"), ("ai", greeting)], HOURS_AGO)
    _dialogue(business.id, "deep", [("customer", "/start promo_12"), ("ai", greeting)], HOURS_AGO)
    for n, hello in enumerate(["Здравствуйте", "Добрый день!", "Салам алейкум", "Саламатсызбы", "Привет)"]):
        _dialogue(business.id, f"hello{n}", [("customer", hello), ("ai", greeting)], HOURS_AGO)
    assert _pending(business) == []

    # Start, then a real question: listed under the question, the command still among the lines as it was written
    asked = _dialogue(business.id, "asked", [("customer", "/start"), ("ai", greeting)] + ASKED, HOURS_AGO)
    got = _pending(business)
    assert [(i.conversation_id, i.question) for i in got] == [(asked, ASKED[0][1])]
    assert got[0].lines[0] == ("customer", "/start")


def test_start_tapped_in_the_real_bot_is_not_in_the_review_or_in_monday_s_report(business):
    """Through the engine, as Telegram sends it: the command is stored as the customer's words, the greeting as the AI's."""
    with db.new_session() as s:
        said = handle_incoming(s, s.get(Business, business.id), IncomingMessage("telegram", "777", "command", "/start", "Нурлан", "tg:777:1"),
                               lambda: FakeLLM(), NOW_UTC - HOURS_AGO)
        s.commit()
    assert said.reply  # the bot greeted
    assert _pending(business) == []
    with db.new_session() as s:
        assert "Разбор недели" not in weekly_report_text(s, s.get(Business, business.id), NOW_UTC)


def test_a_dialogue_that_opens_with_a_greeting_is_filed_under_what_the_customer_wanted(business):
    _dialogue(business.id, "g", [("customer", "Здравствуйте"), ("ai", "Здравствуйте! Чем помочь?"),
                                 ("customer", "Хочу узнать цену на имплант"), ("ai", "Имплант — от 35 000 сом. Записать вас на консультацию?"),
                                 ("customer", "Дорого, подумаю"), ("ai", "Хорошо! Пишите, когда будет удобно.")], HOURS_AGO)
    _dialogue(business.id, "k", [("customer", "Саламатсызбы!"), ("ai", "Саламатсызбы! Кандай жардам берейин?"),
                                 ("customer", "Тиш агартуунун баасын билгим келет"), ("ai", "Тиш агартуу 5 000 сомдон.")], HOURS_AGO)
    assert sorted(i.question for i in _pending(business)) == ["Тиш агартуунун баасын билгим келет", "Хочу узнать цену на имплант"]
    # a greeting with the request in it is the request
    _dialogue(business.id, "w", [("customer", "Добрый день, нужна справка для бассейна"), ("ai", "Справку выдаёт терапевт.")], HOURS_AGO)
    assert "Добрый день, нужна справка для бассейна" in [i.question for i in _pending(business)]


def test_the_same_answer_taught_twice_is_one_entry(business, settings, rt):
    cid = _dialogue(business.id, "t", ASKED, HOURS_AGO)
    with TestClient(create_app(settings, rt, init=False)) as c:
        h = auth(sign_in(c).json()["token"])
        body = {"action": "teach", "question": "Сколько стоит отбеливание?", "answer": "7 000 сом."}
        first = c.post(f"/api/mobile/review/{cid}", headers=h, json=body)
        again = c.post(f"/api/mobile/review/{cid}", headers=h, json=body)  # the same tap: a try again after a slow answer
        assert (first.status_code, again.status_code) == (200, 200) and again.json()["saved"] is True
        other = c.post(f"/api/mobile/review/{cid}", headers=h, json=dict(body, answer="От 7 000 сом, точнее скажет врач."))
        assert other.status_code == 200
    with db.new_session() as s:
        answers = s.exec(select(Faq.answer).where(Faq.business_id == business.id, Faq.question == body["question"])).all()
    assert sorted(answers) == ["7 000 сом.", "От 7 000 сом, точнее скажет врач."]  # a different answer is another entry


def test_a_mailing_to_many_old_chats_does_not_push_the_week_s_dialogue_out_of_sight(business):
    lost = _dialogue(business.id, "lost", ASKED, timedelta(days=2))  # asked the day before yesterday, left with nothing
    sent = NOW_UTC - timedelta(days=1)
    with db.new_session() as s:  # yesterday's mailing: more old chats than the review looks at, each newer than `lost`
        for n in range(weekly_review.SCANNED + 10):
            old = NOW_UTC - timedelta(days=60 + n)
            conv = Conversation(business_id=business.id, channel="telegram", chat_id=f"old{n}", customer_name=f"Клиент {n}",
                                last_message_at=sent, created_at=old)
            s.add(conv)
            s.flush()
            for role, text, at in (("customer", "Сколько стоит чистка зубов?", old), ("ai", "Чистка — 2 000 сом.", old),
                                   ("ai", "Акция недели: чистка −20%!", sent)):
                s.add(Message(business_id=business.id, conversation_id=conv.id, role=role, text=text, created_at=at))
        s.commit()
    assert [i.conversation_id for i in _pending(business)] == [lost]
