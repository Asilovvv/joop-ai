"""After a table or a karaoke room is reserved, the chat says «бронь» too, in Russian and Kyrgyz.

Found by the independent review of 16 Dec (after #425 and #430): the page and the reminder said «бронь», but the
customer's chat said «Ваша запись: Пт 06.11 12:00, Стол 1», «Отменила вашу запись», «перенесла вашу запись», and the
waiting list, the prepayment, the invitation to come again and the offer of an extra said «записать», «закрепить
запись», «добавлю к записи»."""

from datetime import datetime, timedelta

import pytest
from sqlmodel import select

from joop import confirmations, db, deposits, followups, selfservice, upsell, waitlist
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Booking, Business, Service, Slot, Staff

from .conftest import NOW_UTC, FakeLLM
from .test_place_pages import company

SIGN_UP = ("запис", "Запис")
SIGN_UP_KY = ("жазыл", "Жазыл", "жазып", "Жазып")


def say(bid: int, text: str, reply: AgentReply, ext: str, chat: str = "c1"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, bid), IncomingMessage("telegram", chat, "text", text, "Айбек", ext),
                              lambda: FakeLLM([reply]), NOW_UTC)
        s.commit()
        return out


def a_free_time(bid: int) -> int:
    with db.new_session() as s:
        return s.exec(select(Slot.id).where(Slot.business_id == bid, Slot.status == "free",
                                            Slot.start >= datetime(2026, 11, 6)).order_by(Slot.start)).first()


def test_a_table_reserved_in_the_chat_is_a_reservation_then_cancelled(engine):
    bid = company("restaurant")
    out = say(bid, "Столик на двоих на пятницу, Айбек 0555 123 456",
              AgentReply("Забронировала для вас столик!", booking={"slot_id": a_free_time(bid), "name": "Айбек",
                                                                    "phone": "0555123456", "service": "", "preferred_time": "",
                                                                    "party_size": 2}), "m1")
    assert "Ваша бронь: Пт 06.11 12:00, Стол 1." in out.reply
    gone = say(bid, "Отмените, пожалуйста, мою бронь", AgentReply("Отменила.", change={"booking_id": out.booking_id,
                                                                                        "action": "cancel", "slot_id": None}), "m2")
    assert gone.reply.startswith("Отменила вашу бронь на Пт 06.11 12:00.")
    for word in SIGN_UP:
        assert word not in out.reply and word not in gone.reply, word


def test_a_reservation_moved_in_the_chat(engine):
    bid = company("restaurant")
    out = say(bid, "Столик на двоих на пятницу, Айбек 0555 123 456",
              AgentReply("Забронировала!", booking={"slot_id": a_free_time(bid), "name": "Айбек", "phone": "0555123456",
                                                    "service": "", "preferred_time": "", "party_size": 2}), "m1")
    with db.new_session() as s:
        later = s.exec(select(Slot.id).where(Slot.business_id == bid, Slot.status == "free",
                                             Slot.start >= datetime(2026, 11, 7)).order_by(Slot.start)).first()
    moved = say(bid, "Перенесите на субботу", AgentReply("Перенесла.", change={"booking_id": out.booking_id,
                                                                                "action": "move", "slot_id": later}), "m2")
    assert "перенесла вашу бронь на" in moved.reply and "запис" not in moved.reply


@pytest.mark.parametrize("kyrgyz", [False, True])
def test_the_fixed_texts_of_a_place(kyrgyz, engine):
    bid = company("leisure")
    with db.new_session() as s:
        b = s.get(Business, bid)
        b.deposit_details = "MBank 0555 000 000"
        room = s.exec(select(Staff).where(Staff.business_id == bid)).first()
        slot = s.exec(select(Slot).where(Slot.business_id == bid)).first()
        service = s.exec(select(Service).where(Service.business_id == bid)).first()
        booking = Booking(business_id=bid, start=datetime(2026, 11, 6, 12), staff_name=room.name, deposit_status="awaiting",
                          deposit_due=500, deposit_deadline=NOW_UTC + timedelta(hours=3))
        texts = [confirmations.with_booking("Готово!", booking, kyrgyz, place=True),
                 waitlist.offer_text(slot, room, kyrgyz, place=True),
                 deposits.reply_line(b, booking, NOW_UTC, kyrgyz),
                 followups.return_text(b, service, 30, kyrgyz)]
    if kyrgyz:
        assert "Брондооңуз:" in texts[0] and "брондоп коёюнбу" in texts[1] and "Брондоону бекитүү" in texts[2]
        assert "Кайра брондоп коёюнбу" in texts[3]
    else:
        assert "Ваша бронь:" in texts[0] and "Забронировать для вас?" in texts[1]
        assert "Чтобы закрепить бронь, нужна предоплата 500 сом" in texts[2] and "Забронировать для вас снова?" in texts[3]
    for text in texts:
        for word in SIGN_UP_KY if kyrgyz else SIGN_UP:
            assert word not in text, (word, text)


def test_an_extra_is_added_to_the_reservation(engine):
    bid = company("leisure")
    with db.new_session() as s:
        b = s.get(Business, bid)
        base, extra = s.exec(select(Service).where(Service.business_id == bid, Service.price_value > 0)
                             .order_by(Service.id).limit(2)).all()
        base.upsell_id = extra.id
        s.add(base)
        booking = Booking(business_id=bid, start=datetime(2026, 11, 6, 12), staff_name="Комната 1", service=base.name)
        s.add(booking)
        s.flush()
        ru, ky = upsell.offer(s, b, booking, False), upsell.offer(s, b, booking, True)
    assert "добавлю к брони" in ru and "запис" not in ru
    assert "Брондоого" in ky and "Жазылуу" not in ky


def test_a_visit_to_a_person_reads_as_it_did(engine):
    bid = company("dental")
    out = say(bid, "Хочу на чистку в пятницу, Айбек 0555 123 456",
              AgentReply("Записала!", booking={"slot_id": a_free_time(bid), "name": "Айбек", "phone": "0555123456",
                                               "service": "", "preferred_time": "", "party_size": 1}), "m1")
    assert "Ваша запись: Пт 06.11" in out.reply
    with db.new_session() as s:
        b = s.get(Business, bid)
        slot = s.exec(select(Slot).where(Slot.business_id == bid)).first()
        service = s.exec(select(Service).where(Service.business_id == bid)).first()
        assert "Записать вас?" in waitlist.offer_text(slot, None, False)
        assert "Записать вас снова?" in followups.return_text(b, service, 30, False)
    assert selfservice is not None  # the module whose cancel and move texts the café tests above read


# --- found by the same review: words of karaoke and of spheres that take orders and book visits -------------------


def test_karaoke_and_mixed_spheres_have_their_own_words():
    from joop import funnel
    from joop.niches import get_pack

    leisure, cafe, mixed = get_pack("leisure"), get_pack("restaurant"), get_pack("other_mixed")
    assert (funnel.words(leisure).booked, funnel.words(leisure).request) == ("Забронировал", "бронь")
    assert leisure.results("gen") == ["броней"]
    assert cafe.results("gen") == ["заказов", "броней"] and funnel.words(cafe).booked == "Заказ или бронь"
    # a business that takes orders and books visits to a person is not a café: no «брони» there
    assert mixed.results("gen") == ["заказов", "записей"] and funnel.words(mixed).booked == "Заказ или запись"


def test_a_cafe_s_api_and_crm_lines_speak_of_reservations(engine, settings, rt):
    from .test_panel_words_niche import pages_of

    pages = pages_of(settings, rt, "restaurant", ("/panel/api", "/panel/channels"))
    assert "Брони, заказы, заявки и клиенты сами уходят" in pages["/panel/api"]
    assert "Как только ИИ оформил бронь, принял заказ или заявку" in pages["/panel/api"]
    assert "Каждая бронь, заявка и заказ, которые принял ИИ, появятся в вашей amoCRM" in pages["/panel/channels"]
    # «Запись через API» stays the name of the API's switch: it books any free time, a table's too


def test_a_cafe_s_done_order_finishes_the_request_while_a_reservation_is_ahead(engine):
    from joop import funnel
    from joop.models import Conversation, Lead, Order

    bid = company("restaurant")
    with db.new_session() as s:
        conv = Conversation(business_id=bid, channel="telegram", chat_id="9", customer_name="Айбек", last_customer_at=NOW_UTC)
        s.add(conv)
        s.flush()
        s.add(Lead(business_id=bid, conversation_id=conv.id, kind="lead", summary="банкет", channel="telegram",
                   created_at=NOW_UTC - timedelta(days=3)))
        s.add(Booking(business_id=bid, conversation_id=conv.id, customer_name="Айбек", start=datetime(2026, 11, 20, 18),
                      channel="telegram", created_at=NOW_UTC - timedelta(days=2)))
        s.add(Order(business_id=bid, conversation_id=conv.id, channel="telegram", total=900, status="done",
                    created_at=NOW_UTC - timedelta(days=2)))
        s.commit()
        funnel.advance(s, s.get(Business, bid), NOW_UTC)
        s.commit()
        assert s.exec(select(Lead).where(Lead.business_id == bid)).one().stage == "visited"
