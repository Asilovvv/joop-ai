"""Broadcast groups count a customer as the customer card does (the second review of 16 Dec, after #460 and #470).

- A hall's event is a visit the day after it, when it is over: the card and the funnel waited, «Были у нас» did not.
- «Давно не заказывали» left out anyone with an order nobody moved from «Новый», however old: where staff never press
  the order statuses the group was always empty and sending was refused.
- A guest who wrote in Telegram and was then booked by staff by phone has a stay with no chat: the groups matched
  stays by chat only, so the guest was «Писали, но не забронировали» and not «Были у нас». A customer is a phone, as
  on the card: a booking made by phone, or in another chat of the same phone, is theirs."""

from datetime import date, timedelta

from sqlmodel import select

from joop import broadcasts, customers, db
from joop.models import Booking, Business, Conversation, Order, Staff, Stay

from .conftest import NOW_UTC
from .test_broadcast_groups_orders_stays import _company, _ids

TODAY = date(2026, 11, 4)  # NOW_UTC in Bishkek
LOCAL_NOW = NOW_UTC + timedelta(hours=6)


def _phone(conv_id: int, phone: str, channel: str = "") -> None:
    with db.new_session() as s:
        conv = s.get(Conversation, conv_id)
        conv.customer_phone = phone
        conv.channel = channel or conv.channel
        s.add(conv)
        s.commit()


def _stay(bid: int, conv: int | None, check_in: date, phone: str = "", days: int = 1) -> None:
    with db.new_session() as s:
        room = s.exec(select(Staff).where(Staff.business_id == bid)).first()
        s.add(Stay(business_id=bid, staff_id=room.id, room_name=room.name, check_in=check_in,
                   check_out=check_in + timedelta(days=days), conversation_id=conv, customer_phone=phone,
                   channel="telegram" if conv else "", source="ai" if conv else "staff"))
        s.commit()


def test_a_halls_event_is_a_visit_the_day_after_it_as_on_the_card(engine):
    bid, (tonight, long_ago, both, never) = _company("banquet")
    _stay(bid, tonight, TODAY)  # a wedding tonight: over tomorrow
    _stay(bid, long_ago, TODAY - timedelta(days=100))
    _stay(bid, both, TODAY - timedelta(days=100))
    _stay(bid, both, TODAY)
    assert _ids(bid, "visited") == {long_ago, both}
    assert _ids(bid, "lapsed", "60") == {long_ago}  # «both» has tonight's event: not «давно не были»
    assert _ids(bid, "no_booking") == {never}
    with db.new_session() as s:  # the card says the same of tonight's customer
        card = next(c for c in customers.cards(s, s.get(Business, bid)).values()
                    if any(conv.id == tonight for conv in c.conversations))
        assert card.visits == 0


def test_an_old_order_nobody_moved_from_new_is_an_old_order(engine):
    bid, (untouched, accepted, sent, never) = _company("water")
    with db.new_session() as s:
        for conv, status in ((untouched, "new"), (accepted, "accepted"), (sent, "sent")):
            s.add(Order(business_id=bid, conversation_id=conv, channel="telegram", total=300, status=status,
                        created_at=NOW_UTC - timedelta(days=90)))
        s.commit()
    assert _ids(bid, "lapsed_order", "60") == {untouched}  # accepted or sent: staff have it on its way
    assert _ids(bid, "ordered") == {untouched, accepted, sent} and _ids(bid, "no_order") == {never}


def test_a_guest_booked_by_staff_by_phone_is_a_guest(engine):
    bid, (phoned, ahead, other, never) = _company("hotel")
    _phone(phoned, "+996 700 111 222")
    _stay(bid, None, TODAY - timedelta(days=100), phone="0700 111 222", days=2)  # booked by phone: no chat
    _phone(ahead, "+996 700 333 444")
    _stay(bid, None, TODAY + timedelta(days=10), phone="0700333444", days=2)
    assert _ids(bid, "visited") == {phoned}
    assert _ids(bid, "lapsed", "60") == {phoned}
    assert _ids(bid, "no_booking") == {other, never}


def test_a_salon_customer_booked_by_phone_or_in_another_chat_is_not_never_booked(engine):
    bid, (phoned, telegram, whatsapp, never) = _company("beauty")
    _phone(phoned, "+996 555 010 101")
    _phone(telegram, "+996 555 020 202")
    _phone(whatsapp, "+996 555 020 202", channel="whatsapp")  # the same customer in WhatsApp
    with db.new_session() as s:
        master = s.exec(select(Staff).where(Staff.business_id == bid)).first()
        s.add(Booking(business_id=bid, staff_id=master.id, staff_name=master.name, start=LOCAL_NOW - timedelta(days=90),
                      customer_name="Айгуль", customer_phone="0555 010 101", status="booked", by_staff=True,
                      service="Маникюр"))  # the admin booked her by phone: no chat
        s.add(Booking(business_id=bid, staff_id=master.id, staff_name=master.name, start=LOCAL_NOW - timedelta(days=10),
                      customer_name="Бермет", customer_phone="+996 555 020 202", conversation_id=telegram,
                      channel="telegram", status="booked"))
        s.commit()
    assert _ids(bid, "no_booking") == {never}
    assert _ids(bid, "visited") == {phoned, telegram, whatsapp}
    assert _ids(bid, "service", "маникюр") == {phoned}
    assert _ids(bid, "lapsed", "60") == {phoned}


def test_a_test_chats_booking_with_a_customers_phone_is_not_theirs(engine):
    bid, (customer, _, _, _) = _company("beauty")
    _phone(customer, "+996 555 030 303")
    with db.new_session() as s:
        test = Conversation(business_id=bid, channel="console", chat_id="panel", last_customer_at=NOW_UTC)
        s.add(test)
        s.commit()
        master = s.exec(select(Staff).where(Staff.business_id == bid)).first()
        s.add(Booking(business_id=bid, staff_id=master.id, staff_name=master.name, start=LOCAL_NOW - timedelta(days=5),
                      customer_name="Тест", customer_phone="0555 030 303", conversation_id=test.id, channel="console",
                      status="booked"))
        s.commit()
    assert customer in _ids(bid, "no_booking") and customer not in _ids(bid, "visited")
    assert broadcasts.LAPSED_DAYS == 60
