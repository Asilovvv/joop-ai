"""A returning customer: the AI knows the last visits and the upcoming one (joop/regulars.py)."""

from datetime import datetime, timedelta

from sqlmodel import select

from joop import db, regulars
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Booking, Business, Conversation

from .conftest import NOW_UTC, FakeLLM


def _say(business_id, rt, text, chat="1001", llm=None):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage("telegram", chat, "text", text, "Айбек", f"tg:{chat}:{text[:12]}"),
                              (lambda: llm) if llm else rt.get_llm, NOW_UTC)
        s.commit()
        return out


def _past(business_id, phone, days_ago, service, staff, chat_conv_id=None, paid=0):
    with db.new_session() as s:
        s.add(Booking(business_id=business_id, conversation_id=chat_conv_id, customer_name="Айбек", customer_phone=phone,
                      service=service, staff_name=staff, start=datetime(2026, 11, 4, 12, 0) - timedelta(days=days_ago),
                      channel="telegram", source="ai", created_at=NOW_UTC - timedelta(days=days_ago + 1), paid_som=paid))
        s.commit()


HISTORY = ("Постоянный клиент: 3 визита, последний — Педикюр у Элина Ким 30.10, до этого Маникюр у Айгерим Садыкова (2 раза). "
           "Если не называет услугу или мастера, можно предложить как в прошлый раз, не настаивая.")


def _three_visits(business_id):
    _past(business_id, "+996555123456", 40, "Маникюр", "Айгерим Садыкова")
    _past(business_id, "+996555123456", 20, "Маникюр", "Айгерим Садыкова")
    _past(business_id, "+996555123456", 5, "Педикюр", "Элина Ким")
    _past(business_id, "+996555000999", 3, "Стрижка", "Нурлан")  # somebody else


def test_a_typed_phone_and_name_do_not_open_another_chats_visits(business, rt):
    """Security review F6: whoever knew a customer's name and phone typed them into a new chat, and the model was
    told that person's visits (service, specialist, date, the upcoming booking) and could say them."""
    _three_visits(business.id)
    with db.new_session() as s:
        s.add(Booking(business_id=business.id, customer_name="Айбек", customer_phone="+996555123456", service="Чистка",
                      staff_name="Айгерим Садыкова", start=datetime(2026, 11, 6, 15, 0), channel="telegram", source="ai"))
        s.commit()
    llm = FakeLLM([AgentReply("Чем помочь?"), AgentReply("На какое время?")])
    _say(business.id, rt, "Привет", llm=llm)
    with db.new_session() as s:
        conv = s.exec(select(Conversation)).one()
        conv.customer_phone = "0555 123 456"  # typed; the chat's name is Айбек, as in those bookings
        s.add(conv)
        s.commit()
    _say(business.id, rt, "Когда я записан?", llm=llm)
    system = llm.calls[1]["system"]
    assert "Постоянный клиент" not in system and "Уже записан" not in system and "Педикюр у Элина Ким" not in system


def test_prompt_names_the_last_visits_when_the_customer_writes_from_that_number_in_whatsapp(business, rt):
    _three_visits(business.id)
    with db.new_session() as s:
        conv = Conversation(business_id=business.id, channel="whatsapp", chat_id="996555123456", customer_name="Айбек")
        s.add(conv)
        s.commit()
        assert regulars.prompt_hint(s, s.get(Business, business.id), conv, datetime(2026, 11, 4, 12, 0)) == "\n" + HISTORY


def test_prompt_names_other_chats_visits_after_a_paid_visit_booked_from_this_chat(business, rt):
    """Independent review, 7 Dec: a booking under the victim's phone that nobody came to opened her visits once
    its time had passed. Only a visit staff took the payment for counts."""
    _three_visits(business.id)
    llm = FakeLLM([AgentReply("Чем помочь?"), AgentReply("На какое время?"), AgentReply("Записать как в прошлый раз?")])
    _say(business.id, rt, "Привет", llm=llm)
    with db.new_session() as s:
        conv = s.exec(select(Conversation)).one()
        conv.customer_phone = "0555 123 456"
        s.add(conv)
        s.commit()
        cid = conv.id
    _past(business.id, "+996555123456", 2, "Маникюр", "Айгерим Садыкова", chat_conv_id=cid)  # booked here, did not come
    _say(business.id, rt, "Когда я был?", llm=llm)
    assert "4 визита" not in llm.calls[1]["system"] and "Элина Ким" not in llm.calls[1]["system"]  # this chat's own booking only
    _past(business.id, "+996555123456", 1, "Маникюр", "Айгерим Садыкова", chat_conv_id=cid, paid=700)  # came and paid
    _say(business.id, rt, "Хочу записаться", llm=llm)
    system = llm.calls[2]["system"]
    assert "Постоянный клиент: 5 визитов, последний — Маникюр у Айгерим Садыкова 03.11" in system


def test_prompt_mentions_the_upcoming_booking_so_it_is_not_doubled(business, rt):
    with db.new_session() as s:
        conv = Conversation(business_id=business.id, channel="telegram", chat_id="1001", customer_phone="+996555123456")
        s.add(conv)
        s.flush()
        s.add(Booking(business_id=business.id, conversation_id=conv.id, customer_name="Айбек", customer_phone="+996555123456",
                      service="Чистка", staff_name="Айгерим Садыкова", start=datetime(2026, 11, 6, 15, 0), channel="telegram", source="ai"))
        s.commit()
    llm = FakeLLM([AgentReply("Вы записаны на пятницу.")])
    _say(business.id, rt, "Когда я записан?", llm=llm)
    assert "Уже записан(а): Пт 06.11 15:00 — Чистка у Айгерим Садыкова. Второй раз не записывай, если не просит ещё одну запись." in llm.calls[0]["system"]
    with db.new_session() as s:
        assert regulars.prompt_hint(s, s.get(Business, business.id), Conversation(business_id=business.id, channel="telegram", chat_id="x"),
                                    datetime(2026, 11, 4, 12, 0)) == ""
