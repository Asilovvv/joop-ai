"""Staff cancel a visit: the customer hears of it in the chat they booked in, as they hear of a move.

Until now a cancel from the panel or the app freed the time and told nobody: «Клиенту сообщите сами». A customer
booked by the AI in Telegram came to a cancelled visit. Now the chat gets the time, whose it was and how to pick
another, where the channel lets the business write first; staff are told when they must call themselves.
"""

from datetime import datetime

from joop import db
from joop.models import Booking, Business, Message
from joop.reschedule import cancelled_text

from .test_mobile import _chat_booking, auth, book, sign_in, tomorrow_slots
from .test_web import client, login  # noqa: F401  (fixture)


def _sent_to(rt, chat):
    return [text for to, text, *_ in rt.tg.sent if to == chat]


def test_the_panel_cancels_a_chat_booking_and_the_customer_is_told(client, business, rt):  # noqa: F811
    slot = tomorrow_slots(business.id)[0]
    booking_id = _chat_booking(business.id, slot)
    token = login(client)
    r = client.post(f"/panel/bookings/{booking_id}/cancel", data={"csrf": token})
    assert "Запись отменена, время снова свободно. Клиенту написали в чат." in r.text
    told = _sent_to(rt, "9001")
    assert len(told) == 1 and "отменена" in told[0] and slot.start.strftime("%H:%M") in told[0] and "Айгерим Садыкова" in told[0]
    assert "напишите сюда" in told[0]
    with db.new_session() as s:
        booking = s.get(Booking, booking_id)
        assert booking.status == "cancelled"
        kept = [m.text for m in s.query(Message).filter(Message.conversation_id == booking.conversation_id)]
        assert told[0] in kept  # the dialogue shows what the customer got


def test_the_app_cancels_and_says_whether_the_customer_was_told(client, business, rt):  # noqa: F811
    slots = tomorrow_slots(business.id)
    in_chat, by_hand = _chat_booking(business.id, slots[0]), book(business.id, slots[1], name="Бакыт", channel="")
    h = auth(sign_in(client).json()["token"])
    r = client.post(f"/api/mobile/bookings/{in_chat}/cancel", headers=h).json()
    assert r["told"] is True and r["booking"]["status"] == "cancelled" and len(_sent_to(rt, "9001")) == 1
    count = len(rt.tg.sent)
    r = client.post(f"/api/mobile/bookings/{by_hand}/cancel", headers=h).json()
    assert r["told"] is False and len(rt.tg.sent) == count  # booked by phone: staff call this customer themselves
    assert client.post(f"/api/mobile/bookings/{in_chat}/cancel", headers=h).status_code == 409  # told once, not twice
    assert len(rt.tg.sent) == count


def test_a_booking_without_a_chat_leaves_the_call_to_staff(client, business, rt):  # noqa: F811
    by_hand = book(business.id, tomorrow_slots(business.id)[1], name="Бакыт", channel="")
    token = login(client)
    r = client.post(f"/panel/bookings/{by_hand}/cancel", data={"csrf": token})
    assert "Сообщите клиенту сами: написать ему из Joop сейчас нельзя." in r.text and rt.tg.sent == []


def test_a_kyrgyz_chat_is_told_in_kyrgyz(client, business, rt):  # noqa: F811
    booking_id = _chat_booking(business.id, tomorrow_slots(business.id)[0])
    with db.new_session() as s:
        conv_id = s.get(Booking, booking_id).conversation_id
        s.add(Message(business_id=business.id, conversation_id=conv_id, role="customer", text="Эртең саат 10го жазып коюңузчу"))
        s.commit()
    h = auth(sign_in(client).json()["token"])
    assert client.post(f"/api/mobile/bookings/{booking_id}/cancel", headers=h).json()["told"] is True
    assert "жокко чыгарылды" in _sent_to(rt, "9001")[0]


def test_a_visit_already_past_is_cancelled_without_a_word(client, business, rt):  # noqa: F811
    """Cancelling yesterday's no-show tidies the list; the customer is not told of a visit that is over."""
    booking_id = _chat_booking(business.id, tomorrow_slots(business.id)[0])
    with db.new_session() as s:
        booking = s.get(Booking, booking_id)
        booking.start = datetime(2026, 11, 4, 10, 0)  # this morning in Bishkek; it is 23:14 now
        s.add(booking)
        s.commit()
    h = auth(sign_in(client).json()["token"])
    r = client.post(f"/api/mobile/bookings/{booking_id}/cancel", headers=h).json()
    assert r["told"] is False and r["booking"]["status"] == "cancelled" and rt.tg.sent == []


def test_a_table_is_a_bronь_and_a_booking_without_a_person_names_nobody():
    start = datetime(2026, 11, 5, 19, 0)
    table = cancelled_text(Business(name="Нават", slug="navat", niche="restaurant"), Booking(start=start, staff_name="Стол 4"), False)
    assert table.startswith("Ваша бронь на ") and "(Стол 4)" in table and "19:00" in table
    nobody = cancelled_text(Business(name="Ак-Тиш", slug="aktish", niche="dental"), Booking(start=start, staff_name=""), False)
    assert nobody.startswith("Ваша запись на ") and "()" not in nobody


def test_a_cafes_cancel_in_the_panel_is_a_reservation(client, business, rt):  # noqa: F811
    """The review of 16 Dec after #469: the panel said «Запись отменена» to a café or a karaoke whose customer is told
    «Ваша бронь … отменена»."""
    by_hand = book(business.id, tomorrow_slots(business.id)[1], name="Бакыт", channel="")
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.niche = "restaurant"
        s.add(b)
        s.commit()
    token = login(client)
    r = client.post(f"/panel/bookings/{by_hand}/cancel", data={"csrf": token})
    assert "Бронь отменена, время снова свободно." in r.text and "Запись отменена" not in r.text
