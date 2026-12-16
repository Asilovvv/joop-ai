"""When Joop cannot tell the customer of a cancel or a move, staff get the words to send from their own phone.

The app offers them in WhatsApp in one tap (mobile/lib/ui/phone_actions.dart): the same notice the chat would have
got, opened with the business's name, since it reaches the customer from a personal number, in the chat's language.
"""

from datetime import timedelta

from joop import db
from joop import stays as stays_mod
from joop.models import Booking, Business, Conversation, Message

from .conftest import NOW_UTC
from .test_mobile import _chat_booking, auth, book, client, sign_in, tomorrow_slots  # noqa: F401  (fixture)
from .test_stays import TODAY, hotel


def _whatsapp_chat_booking(business_id, slot, kyrgyz=False) -> int:
    """A booking made in a WhatsApp chat that Joop cannot write to now (no WhatsApp connected here)."""
    with db.new_session() as s:
        conv = Conversation(business_id=business_id, channel="whatsapp", chat_id="996700000001", customer_name="Айгуль")
        s.add(conv)
        s.flush()
        if kyrgyz:
            s.add(Message(business_id=business_id, conversation_id=conv.id, role="customer", text="Эртеңге жазып коюңузчу"))
        s.commit()
        conv_id = conv.id
    booking_id = book(business_id, slot)
    with db.new_session() as s:
        row = s.get(Booking, booking_id)
        row.conversation_id = conv_id
        s.add(row)
        s.commit()
    return booking_id


def test_a_cancel_nobody_could_be_told_of_comes_with_the_words_to_send(client, business, rt):  # noqa: F811
    slots = tomorrow_slots(business.id)
    by_phone = book(business.id, slots[1], name="Бакыт", channel="")
    h = auth(sign_in(client).json()["token"])
    r = client.post(f"/api/mobile/bookings/{by_phone}/cancel", headers=h).json()
    when = slots[1].start
    assert r["tell_yourself"] is True
    assert r["message"].startswith("Здравствуйте! Это «Ак-Тиш Дент». Ваша запись на ")
    assert f"{when:%d.%m} {when:%H:%M}" in r["message"] and r["message"].endswith("Если хотите выбрать другое время — напишите сюда.")
    in_chat = _chat_booking(business.id, slots[0])  # a Telegram chat Joop writes to itself: nothing for staff to send
    r = client.post(f"/api/mobile/bookings/{in_chat}/cancel", headers=h).json()
    assert r["told"] is True and r["message"] == ""


def test_the_words_follow_the_chat_s_language(client, business, rt):  # noqa: F811
    booking_id = _whatsapp_chat_booking(business.id, tomorrow_slots(business.id)[0], kyrgyz=True)
    h = auth(sign_in(client).json()["token"])
    r = client.post(f"/api/mobile/bookings/{booking_id}/cancel", headers=h).json()
    assert r["told"] is False and r["tell_yourself"] is True
    assert r["message"].startswith("Саламатсызбы! Бул «Ак-Тиш Дент». Жазылууңуз ") and "жокко чыгарылды" in r["message"]


def test_a_visit_already_over_has_nothing_to_send(client, business, rt):  # noqa: F811
    booking_id = book(business.id, tomorrow_slots(business.id)[0], channel="")
    with db.new_session() as s:
        row = s.get(Booking, booking_id)
        row.start = row.start - timedelta(days=2)
        s.add(row)
        s.commit()
    h = auth(sign_in(client).json()["token"])
    r = client.post(f"/api/mobile/bookings/{booking_id}/cancel", headers=h).json()
    assert (r["tell_yourself"], r["message"]) == (False, "")


def test_a_move_nobody_could_be_told_of_comes_with_the_words_to_send(client, business, rt):  # noqa: F811
    slots = tomorrow_slots(business.id)
    by_phone = book(business.id, slots[0], name="Бакыт", channel="")
    h = auth(sign_in(client).json()["token"])
    r = client.post(f"/api/mobile/bookings/{by_phone}/move", json={"slot_id": slots[3].id}, headers=h).json()
    assert r["told"] is False
    assert r["message"].startswith("Здравствуйте! Это «Ак-Тиш Дент». Ваша запись перенесена на ")
    assert slots[3].start.strftime("%H:%M") in r["message"]
    in_chat = _chat_booking(business.id, slots[1])
    r = client.post(f"/api/mobile/bookings/{in_chat}/move", json={"slot_id": slots[4].id}, headers=h).json()
    assert r["told"] is True and r["message"] == ""


def test_a_stay_booked_by_phone_comes_with_the_words_to_send(client, engine, rt):  # noqa: F811
    b, rooms = hotel()
    with db.new_session() as s:
        stay, _ = stays_mod.book_by_staff(s, s.get(Business, b.id), rooms["Семейный номер"].id, TODAY + timedelta(days=20),
                                          TODAY + timedelta(days=22), 2, "Бакыт", "0700112233", TODAY, NOW_UTC)
        s.commit()
        stay_id = stay.id
    h = auth(sign_in(client, "hotel", "hotel-pass").json()["token"])
    r = client.post(f"/api/mobile/stays/{stay_id}/cancel", headers=h).json()
    first, last = TODAY + timedelta(days=20), TODAY + timedelta(days=22)
    assert (r["told"], r["tell_yourself"]) == (False, True)
    assert r["message"] == (f"Здравствуйте! Это «Гостевой дом». Ваша бронь «Семейный номер» на {first:%d.%m.%Y}–{last:%d.%m.%Y} "
                            "отменена. Если хотите выбрать другие даты — напишите сюда.")
    again = client.post(f"/api/mobile/stays/{stay_id}/cancel", headers=h).json()
    assert (again["tell_yourself"], again["message"]) == (False, "")
