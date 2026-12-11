"""«Разбор недели» shows only questions customers asked this week (independent review of #405): a broadcast to an old
chat, or «стоп» to it, is not a dialogue the AI lost; the customer's messenger name shows; the page names only what
this niche's customers can come away with."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from joop import db, weekly_review
from joop.broadcasts import OPT_OUT_REPLY, OPT_OUT_REPLY_KY
from joop.models import Business, Conversation, Message
from joop.niches import get_pack
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of

QUESTION = "Сколько стоит чистка зубов?"


def _conv(business_id: int, chat: str, msgs: list[tuple[str, str, object]], name: str = "", display: str = "") -> int:
    with db.new_session() as s:
        conv = Conversation(business_id=business_id, channel="telegram", chat_id=chat, customer_name=name,
                            display_name=display, last_message_at=msgs[-1][2], created_at=msgs[0][2])
        s.add(conv)
        s.flush()
        for role, text, at in msgs:
            s.add(Message(business_id=business_id, conversation_id=conv.id, role=role, text=text, created_at=at))
        s.commit()
        return conv.id


def _pending(business_id: int) -> list[int]:
    with db.new_session() as s:
        return [i.conversation_id for i in weekly_review.pending(s, s.get(Business, business_id), NOW_UTC)]


def test_a_broadcast_to_an_old_chat_is_not_this_week_s_dialogue(business):
    old, sent = NOW_UTC - timedelta(days=60), NOW_UTC - timedelta(days=1)
    cid = _conv(business.id, "old", [("customer", QUESTION, old), ("ai", "Чистка — 2 000 сом.", old + timedelta(minutes=1)),
                                     ("ai", "Акция недели: чистка −20%!", sent)])
    assert cid not in _pending(business.id)


def test_a_question_this_week_followed_by_a_broadcast_still_shows(business):
    asked, sent = NOW_UTC - timedelta(days=2), NOW_UTC - timedelta(days=1)
    cid = _conv(business.id, "new", [("customer", QUESTION, asked), ("ai", "Чистка — 2 000 сом.", asked + timedelta(minutes=1)),
                                     ("ai", "Акция недели: чистка −20%!", sent)])
    assert _pending(business.id) == [cid]


@pytest.mark.parametrize("word,reply", [("стоп", OPT_OUT_REPLY), ("Отписаться", OPT_OUT_REPLY), ("токтотуңуз", OPT_OUT_REPLY_KY)])
def test_stop_to_a_broadcast_is_not_a_lost_question(business, word, reply):
    at = NOW_UTC - timedelta(days=1)
    cid = _conv(business.id, "stop", [("ai", "Акция недели: чистка −20%!", at), ("customer", word, at + timedelta(minutes=5)),
                                      ("ai", reply, at + timedelta(minutes=5))])
    assert cid not in _pending(business.id)


def test_a_question_before_stop_still_shows_without_the_opt_out_lines(business):
    at = NOW_UTC - timedelta(days=1)
    cid = _conv(business.id, "both", [("customer", QUESTION, at), ("ai", "Чистка — 2 000 сом.", at + timedelta(minutes=1)),
                                      ("customer", "стоп", at + timedelta(minutes=9)), ("ai", OPT_OUT_REPLY, at + timedelta(minutes=9))])
    with db.new_session() as s:
        [item] = weekly_review.pending(s, s.get(Business, business.id), NOW_UTC)
    assert item.conversation_id == cid and item.question == QUESTION
    assert [text for _, text in item.lines] == [QUESTION, "Чистка — 2 000 сом."]


def test_the_messenger_name_shows_when_the_customer_gave_none(business):
    at = NOW_UTC - timedelta(hours=5)
    _conv(business.id, "dn", [("customer", QUESTION, at - timedelta(minutes=1)), ("ai", "2 000 сом.", at)], display="Айгуль")
    _conv(business.id, "both", [("customer", QUESTION, at - timedelta(minutes=3)), ("ai", "2 000 сом.", at - timedelta(minutes=2))],
          name="Айбек", display="aibek_99")
    with db.new_session() as s:
        names = [i.customer for i in weekly_review.pending(s, s.get(Business, business.id), NOW_UTC)]
    assert names == ["Айгуль", "Айбек"]


def test_left_without_names_only_this_niche_s_outcomes():
    assert "записи" not in weekly_review.left_without(get_pack("bakery"))
    assert "брони" in weekly_review.left_without(get_pack("hotel"))
    assert "записи" not in weekly_review.left_without(get_pack("hotel"))
    assert "записи" in weekly_review.left_without(get_pack("dental"))
    assert "заказа" not in weekly_review.left_without(get_pack("dental"))


@pytest.mark.parametrize("niche,absent", [("bakery", "записи"), ("hotel", "записи")])
def test_the_review_page_names_this_niche_s_outcomes(settings, rt, engine, niche, absent):
    with db.new_session() as s:
        b = create_business(s, slug="nb", name="Бизнес", password="nb-pass-12", niche=niche, demo=True, now_utc=NOW_UTC)
        s.commit()
        bid = b.id
    at = NOW_UTC - timedelta(hours=5)
    _conv(bid, "x", [("customer", "Сколько стоит на двоих?", at - timedelta(minutes=1)), ("ai", "3 000 сом.", at)])
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "nb", "password": "nb-pass-12", "csrf": csrf_of(c.get("/login").text)})
        html = c.get("/panel/faq").text
    review = html[html.index('id="review"'):]
    review = review[:review.index("</p>")]
    assert "клиент ушёл без" in review and absent not in review
