"""A reserved place says «бронь» in the replies that follow the texts #443 changed (independent review of 16 Dec).

A karaoke's upsell offer said «добавлю к брони», but «да» answered «…к вашей записи», «нет» «запись остаётся как
есть». The deposit request said «закрепить бронь», the reply to a receipt «подтвердит запись», the automatic release
«запишу снова». The follow-up to a customer who went quiet offered «могу записать вас», and the «Пустые окна»
invitation «Записать вас?»; in Kyrgyz it put a karaoke room (and a clinic) in a «салон» with a «чебер»."""

from datetime import datetime, timedelta

from sqlmodel import select

from joop import db, deposits, gaps, unfinished, upsell
from joop.channels.base import IncomingMessage
from joop.models import Booking, Business, Conversation, Message, Service, Slot

from .conftest import NOW_UTC
from .test_place_pages import company


def _chat(s, bid):
    conv = Conversation(business_id=bid, channel="telegram", chat_id="77", customer_name="Айбек", last_customer_at=NOW_UTC)
    s.add(conv)
    s.flush()
    return conv


def test_the_deposit_of_a_place_is_confirmed_and_released_as_a_reservation(engine, rt, monkeypatch):
    bid = company("leisure")
    with db.new_session() as s:
        b = s.get(Business, bid)
        b.deposit_amount, b.deposit_details, b.deposit_auto_cancel = 500, "MBank 0555 000 000", True
        s.add(b)
        conv = _chat(s, bid)
        booking = Booking(business_id=bid, conversation_id=conv.id, start=datetime(2026, 11, 6, 12), staff_name="Комната 1",
                          channel="telegram", chat_id="77", deposit_status="awaiting", deposit_due=500,
                          deposit_deadline=NOW_UTC + timedelta(hours=3))
        s.add(booking)
        s.flush()
        got = deposits.capture(s, b, conv, IncomingMessage("telegram", "77", "text", "оплатила", "Айбек", "x1"), "оплатила", NOW_UTC)
        assert got.reply == "Спасибо! Администратор проверит оплату и подтвердит бронь." and "по брони" in got.note
        booking.deposit_status = "awaiting"
        s.add(booking)
        s.commit()
    sent = []
    monkeypatch.setattr(deposits, "deliver_to_chat", lambda s, rt, b, conv, text, now: sent.append(text) or True)
    with db.new_session() as s:
        deposits.check_deadlines(s, rt, s.get(Business, bid), NOW_UTC + timedelta(hours=4))
        s.commit()
    assert sent and "бронь на Пт 06.11 12:00 снята" in sent[0] and "забронирую снова" in sent[0] and "запиш" not in sent[0]


def test_the_upsell_answers_of_a_place_speak_of_the_reservation(engine):
    bid = company("leisure")
    with db.new_session() as s:
        b = s.get(Business, bid)
        base, extra = s.exec(select(Service).where(Service.business_id == bid, Service.price_value > 0)
                             .order_by(Service.id).limit(2)).all()
        base.upsell_id = extra.id
        s.add(base)
        conv = _chat(s, bid)
        booking = Booking(business_id=bid, conversation_id=conv.id, start=datetime(2026, 11, 6, 12), staff_name="Комната 1",
                          service=base.name, channel="telegram", created_at=NOW_UTC)
        s.add(booking)
        s.flush()
        offer = upsell.offer(s, b, booking, False)
        s.add(Message(business_id=bid, conversation_id=conv.id, role="ai", text="Ваша бронь: …" + offer, created_at=NOW_UTC))
        s.flush()
        reply, note = upsell.capture(s, conv, "да", NOW_UTC)
        assert "к вашей брони на" in reply and "к брони" in note and "запис" not in reply
        booking.upsell_status = "offered"
        s.add(booking)
        s.flush()
        assert upsell.capture(s, conv, "нет", NOW_UTC)[0] == "Хорошо, бронь остаётся как есть."
        booking.upsell_status = "offered"
        s.add(booking)
        s.flush()
        assert upsell.capture(s, conv, "жок", NOW_UTC)[0] == "Макул, брондоо ошол бойдон калат."


def test_the_follow_up_and_the_empty_time_invitation_of_a_place(engine):
    bid = company("leisure")
    with db.new_session() as s:
        b = s.get(Business, bid)
        conv = _chat(s, bid)
        text = unfinished._text(s, b, conv, datetime(2026, 11, 4, 23, 14))
        assert text and "могу забронировать для вас" in text and "запис" not in text
        slot = s.exec(select(Slot).where(Slot.business_id == bid).order_by(Slot.start)).first()
        ru = gaps._text(b, "Айбек", "", "Комната 1", [(slot.start, "Комната 1")], False)
        ky = gaps._text(b, "Айбек", "", "Комната 1", [(slot.start, "Комната 1")], True)
        assert "Забронировать для вас?" in ru and "запис" not in ru.lower() and "у Комната 1" not in ru
        assert "салонунда" not in ky and "чеберде" not in ky and "брондоп" in ky


def test_a_clinic_keeps_its_booking_words_and_loses_the_salon_in_kyrgyz(engine, business):
    with db.new_session() as s:
        b = s.get(Business, business.id)
        slot = s.exec(select(Slot).where(Slot.business_id == b.id).order_by(Slot.start)).first()
        ru = gaps._text(b, "Айбек", "Чистка", "Айгерим", [(slot.start, "Айгерим")], False)
        ky = gaps._text(b, "Айбек", "Чистка", "Айгерим", [(slot.start, "Айгерим")], True)
    assert "есть свободное время у Айгерим" in ru and "Записать вас на «Чистка»?" in ru
    assert "салонунда" not in ky and "чеберде" not in ky and "Айгерим" in ky and "«Чистка» кызматына жазып коёюнбу?" in ky
