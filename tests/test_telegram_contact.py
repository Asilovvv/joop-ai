"""Telegram's «share my contact»: one tap gives the bot the customer's own number, which Telegram vouches for.

After the security review's F6 (#360) a phone typed into a chat no longer opens other chats' visits, so a returning
customer in a new Telegram chat was not recognised until a first visit booked from it. A number shared through the
button is the account's own: it is trusted at once (memberships.trusted_phone).
"""

import json
from datetime import datetime, timedelta

import httpx
from sqlmodel import select

from joop import db, dispatch, regulars
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.channels.telegram import SHARE_CONTACT, TelegramClient, parse_update
from joop.models import Booking, Business, Conversation

from .conftest import NOW_UTC, FakeLLM


def _update(contact=None, text=None, sender=555, message_id=7):
    msg = {"message_id": message_id, "chat": {"id": 555, "type": "private"}, "from": {"id": sender, "first_name": "Айбек"}}
    if contact:
        msg["contact"] = contact
    if text:
        msg["text"] = text
    return {"update_id": 1, "message": msg}


def test_only_the_senders_own_contact_is_a_verified_phone():
    own = parse_update(_update(contact={"phone_number": "996555123456", "user_id": 555}))
    assert own.text == "Мой телефон: +996555123456" and own.verified_phone == "+996555123456"
    assert parse_update(_update(contact={"phone_number": "+996555123456", "user_id": 555})).verified_phone == "+996555123456"
    friend = parse_update(_update(contact={"phone_number": "996555000999", "user_id": 42}))  # a forwarded card
    assert friend.text == "Мой телефон: +996555000999" and friend.verified_phone == ""
    no_account = parse_update(_update(contact={"phone_number": "996555000999"}))  # a number from the address book
    assert no_account.verified_phone == ""
    assert parse_update(_update(text="Мой телефон: 996555123456")).verified_phone == ""  # typed


def test_the_button_is_sent_to_a_bot_chat_and_never_to_the_owners_personal_account():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    client = TelegramClient(httpx.Client(transport=httpx.MockTransport(handler)), "https://api.telegram.org", "T")
    assert client.send_text("777", "Ваш телефон?", ask_contact=True)
    assert client.send_text("bc:conn-1:900", "Ваш телефон?", ask_contact=True)
    assert client.send_text("777", "Спасибо!", drop_contact=True)
    bot, personal, after = (json.loads(r.content) for r in seen)
    assert after["reply_markup"] == {"remove_keyboard": True}
    assert bot["reply_markup"] == {"keyboard": [[{"text": SHARE_CONTACT, "request_contact": True}]],
                                   "resize_keyboard": True, "one_time_keyboard": True}
    assert "reply_markup" not in personal


def _say(rt, business_id, llm_reply, incoming):
    rt._llm = FakeLLM([AgentReply(llm_reply)])
    return dispatch.process_incoming(rt, business_id, incoming, NOW_UTC)


def test_a_reply_asking_for_a_phone_carries_the_button_until_the_number_is_shared(business, rt):
    with db.new_session() as s:  # three visits booked in another chat, months ago
        for days_ago, service in ((40, "Маникюр"), (20, "Маникюр"), (5, "Педикюр")):
            s.add(Booking(business_id=business.id, customer_name="Айбек", customer_phone="+996555123456", service=service,
                          staff_name="Айгерим Садыкова", start=datetime(2026, 11, 4, 12, 0) - timedelta(days=days_ago),
                          channel="telegram", source="ai"))
        s.commit()

    _say(rt, business.id, "Здравствуйте! Чем помочь?", IncomingMessage("telegram", "555", "text", "Привет", "Айбек", "m1"))
    assert rt.tg.asked_contact == []  # nothing about a phone: no button
    _say(rt, business.id, "Оставьте, пожалуйста, ваш телефон.", IncomingMessage("telegram", "555", "text", "Хочу записаться", "Айбек", "m2"))
    assert rt.tg.asked_contact == ["555"]

    _say(rt, business.id, "Спасибо! Ваш телефон записали.",
         parse_update(_update(contact={"phone_number": "996555123456", "user_id": 555})))
    assert rt.tg.asked_contact == ["555"]  # the number is known for sure: the button is not shown again
    assert rt.tg.dropped_contact == ["555"]  # and is taken away with this reply
    with db.new_session() as s:
        conv = s.exec(select(Conversation)).one()
        assert conv.verified_phone == "+996555123456"
        hint = regulars.prompt_hint(s, s.get(Business, business.id), conv, datetime(2026, 11, 4, 12, 0))
        assert "Постоянный клиент: 3 визита, последний — Педикюр у Айгерим Садыкова 30.10" in hint  # recognised in a new chat


def test_no_button_in_whatsapp_or_in_the_owners_personal_telegram(business, rt):
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.wa_phone_number_id, b.wa_access_token, b.telegram_business_connection = "1", "t", "conn-1"
        s.add(b)
        s.commit()
    asks = "Оставьте, пожалуйста, ваш телефон."
    assert not _say(rt, business.id, asks, IncomingMessage("whatsapp", "996555123456", "text", "Запишите", "Айбек", "w1")).ask_contact
    assert not _say(rt, business.id, asks, IncomingMessage("telegram", "bc:conn-1:900", "text", "Запишите", "Айбек", "p1")).ask_contact
    assert rt.tg.asked_contact == [] and len(rt.wa.sent) == 1 and len(rt.tg.sent) == 1


def test_a_number_of_another_country_shared_by_the_button_is_kept_as_it_is(business, rt):
    """Independent review, 7 Dec: Telegram sends the number without «+», and without it only Kyrgyz, Russian and
    Kazakh numbers were read. An Uzbek number was not kept, so the button came back with every reply; a Vietnamese
    one (84…) was read as a Russian +7…."""
    from joop.phone import normalize_phone

    assert normalize_phone("+84912345678") == "+84912345678" and normalize_phone("+8 701 123 45 67") == "+77011234567"
    assert normalize_phone("8 701 123 45 67") == "+77011234567" and normalize_phone("+7 701 123 45 67") == "+77011234567"
    for n, (number, kept) in enumerate((("998901234567", "+998901234567"), ("84912345678", "+84912345678"))):
        _say(rt, business.id, "Спасибо!", parse_update(_update(contact={"phone_number": number, "user_id": 555}, message_id=20 + n)))
        with db.new_session() as s:
            assert s.exec(select(Conversation)).one().verified_phone == kept


def test_no_button_under_a_reply_that_gives_the_business_phone_and_none_after_a_typed_number(business, rt):
    _say(rt, business.id, "Наш телефон: +996 555 000 111, звоните.", IncomingMessage("telegram", "555", "text", "Как позвонить?", "Айбек", "m1"))
    assert rt.tg.asked_contact == []
    _say(rt, business.id, "Оставьте, пожалуйста, ваш телефон.", IncomingMessage("telegram", "555", "text", "Запишите", "Айбек", "m2"))
    assert rt.tg.asked_contact == ["555"]
    out = _say(rt, business.id, "Спасибо, телефон записала.", IncomingMessage("telegram", "555", "text", "0555 123 456", "Айбек", "m3"))
    assert out.drop_contact and not out.ask_contact and rt.tg.dropped_contact == ["555"]  # typed: the button goes too
