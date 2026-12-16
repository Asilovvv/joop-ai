"""«Новый диалог» in «Проверить ИИ» leaves nothing behind: the test's stays, orders and requests are cancelled too.

Found by the independent review of 16 Dec: the page told a hotel «Брони и заявки из теста … «Новый диалог» их
отменяет», but only bookings of a time were cancelled. A room booked in the test chat stayed taken and a real guest
was refused those dates; a shop's test order stayed open and kept its goods off the shelf."""

from datetime import date, timedelta

from sqlmodel import select

from joop import db, stays, stock, try_chat
from fastapi.testclient import TestClient

from joop.models import Business, Conversation, Lead, Order, OrderLine, RoomNight, Service, Staff, Stay
from joop.web.app import create_app

from .conftest import NOW_UTC


def open_test_chat(s, business_id: int) -> Conversation:
    conv = Conversation(business_id=business_id, channel="console", chat_id=try_chat.CHAT_ID, customer_name="Тест",
                        last_customer_at=NOW_UTC)
    s.add(conv)
    s.flush()
    return conv


def company(s, niche: str) -> Business:
    from joop.presets import create_business

    b = create_business(s, slug=f"n-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
    b.example_ok = True
    s.add(b)
    s.flush()
    return b


def test_a_test_stay_is_cancelled_and_its_room_is_free_again(engine, rt):
    with db.new_session() as s:
        b = company(s, "hotel")
        room = s.exec(select(Staff).where(Staff.business_id == b.id)).first()
        conv = open_test_chat(s, b.id)
        check_in = date(2026, 11, 14)
        stay, problem = stays.book_by_staff(s, b, room.id, check_in, check_in + timedelta(days=3), 2, "Тест", "",
                                            date(2026, 11, 4), NOW_UTC)
        assert stay is not None, problem
        stay.conversation_id, stay.channel, stay.source = conv.id, "console", "ai"
        s.add(stay)
        s.commit()
        bid, stay_id, room_id = b.id, stay.id, room.id
        before = stays.free_rooms(s, room, check_in, check_in + timedelta(days=3))
    with db.new_session() as s:
        undone = try_chat.reset(s, rt, s.get(Business, bid))
    assert (undone.total, undone.words()) == (1, "1 бронь")  # the owner is told; before, only bookings were counted
    with db.new_session() as s:
        assert s.get(Stay, stay_id).status == "cancelled"
        assert s.exec(select(RoomNight).where(RoomNight.stay_id == stay_id)).all() == []
        room = s.get(Staff, room_id)
        assert stays.free_rooms(s, room, check_in, check_in + timedelta(days=3)) == before + 1  # a real guest may take it


def test_a_test_order_is_cancelled_and_its_goods_go_back(engine, rt):
    with db.new_session() as s:
        b = company(s, "shop")
        item = s.exec(select(Service).where(Service.business_id == b.id)).first()
        item.stock = 5
        s.add(item)
        conv = open_test_chat(s, b.id)
        order = Order(business_id=b.id, conversation_id=conv.id, channel="console", total=(item.price_value or 0) * 2)
        s.add(order)
        s.flush()
        s.add(OrderLine(order_id=order.id, item_id=item.id, name=item.name, quantity=2, unit_price=item.price_value or 0))
        s.flush()
        stock.take_for_order(s, order.id, NOW_UTC)
        done = Order(business_id=b.id, conversation_id=conv.id, channel="console", total=0, status="done")
        s.add(done)
        s.commit()
        bid, order_id, done_id, item_id = b.id, order.id, done.id, item.id
        assert s.get(Service, item_id).stock == 3
    with db.new_session() as s:
        undone = try_chat.reset(s, rt, s.get(Business, bid))
    assert (undone.total, undone.words()) == (1, "1 заказ")
    with db.new_session() as s:
        assert s.get(Order, order_id).status == "cancelled"
        assert s.get(Service, item_id).stock == 5  # back on the shelf
        assert s.get(Order, done_id).status == "done"  # what was already handed over is history, not undone


def test_a_real_customer_s_stay_and_order_are_not_touched(engine, rt):
    with db.new_session() as s:
        b = company(s, "hotel")
        room = s.exec(select(Staff).where(Staff.business_id == b.id)).first()
        open_test_chat(s, b.id)
        real = Conversation(business_id=b.id, channel="telegram", chat_id="1001", customer_name="Айбек", last_customer_at=NOW_UTC)
        s.add(real)
        s.flush()
        check_in = date(2026, 11, 20)
        stay, _ = stays.book_by_staff(s, b, room.id, check_in, check_in + timedelta(days=1), 1, "Айбек", "", date(2026, 11, 4), NOW_UTC)
        stay.conversation_id = real.id
        s.add(stay)
        s.add(Order(business_id=b.id, conversation_id=real.id, channel="telegram", total=100))
        s.commit()
        bid, stay_id = b.id, stay.id
    with db.new_session() as s:
        try_chat.reset(s, rt, s.get(Business, bid))
    with db.new_session() as s:
        assert s.get(Stay, stay_id).status == "booked"
        assert [o.status for o in s.exec(select(Order).where(Order.business_id == bid)).all()] == ["new"]


def test_the_owner_is_told_what_was_cancelled_and_test_requests_are_closed(engine, settings, rt):
    """The second independent review of 16 Dec: a cancelled test stay or order was counted nowhere (the panel said
    nothing, the app got «cancelled: 0»), and a taxi's test request stayed open in «Заявки», though the page says
    «Новый диалог» cancels «заявки»."""
    from .test_web import csrf_of

    with db.new_session() as s:
        b = company(s, "taxi")
        conv = open_test_chat(s, b.id)
        lead = Lead(business_id=b.id, conversation_id=conv.id, kind="lead", summary="Заявка на поездку", channel="console",
                    created_at=NOW_UTC)
        real = Conversation(business_id=b.id, channel="telegram", chat_id="1001", customer_name="Айбек", last_customer_at=NOW_UTC)
        s.add_all([lead, real])
        s.flush()
        theirs = Lead(business_id=b.id, conversation_id=real.id, kind="lead", summary="Аэропорт", channel="telegram",
                      created_at=NOW_UTC)
        s.add(theirs)
        s.commit()
        lead_id, theirs_id = lead.id, theirs.id
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "n-taxi", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
        page = c.post("/panel/try/reset", data={"csrf": csrf_of(c.get("/panel/try").text)}).text
    assert "Из теста отменено: 1 заявка." in page
    with db.new_session() as s:
        assert s.get(Lead, lead_id).status == "done" and s.get(Lead, theirs_id).status == "new"  # a real request stays open
