"""Broadcast groups for spheres that take orders or book stays.

After #450 a shop, a water delivery or a hotel could write only to «Все, кто писал»: the groups by visits read
bookings, which they have none of. A sphere that takes orders now has «Заказывали у нас», «Давно не заказывали» and
«Писали, но не заказали»; a hotel's, a yurt camp's, a car hire's or a hall's visits are its stays. The text's example
no longer offers «скидка на чистку зубов» to every sphere."""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import broadcasts, db
from joop.models import Broadcast, Business, Conversation, Order, Staff, Stay
from joop.niches import get_pack
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of

TODAY = date(2026, 11, 4)  # NOW_UTC in Bishkek


def _company(niche: str) -> tuple[int, list[int]]:
    """A business with four customers who wrote in Telegram today."""
    with db.new_session() as s:
        b = create_business(s, slug=f"g-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.telegram_bot_token = "123:test"
        convs = [Conversation(business_id=b.id, channel="telegram", chat_id=str(1000 + i), customer_name=f"Клиент {i}",
                              last_customer_at=NOW_UTC) for i in range(4)]
        s.add_all(convs)
        s.commit()
        return b.id, [c.id for c in convs]


def _ids(bid: int, segment: str, arg: str = "") -> set[int]:
    with db.new_session() as s:
        return {c.id for c in broadcasts._group(s, s.get(Business, bid), segment, arg, NOW_UTC)}


def test_a_water_delivery_writes_to_who_ordered_lapsed_and_never_ordered(engine):
    bid, (old, fresh, cancelled, never) = _company("water")
    assert list(broadcasts.segments_for(get_pack("water"))) == ["all", "ordered", "lapsed_order", "no_order"]
    with db.new_session() as s:
        for conv, days, status in ((old, 90, "done"), (fresh, 5, "done"), (cancelled, 30, "cancelled")):
            s.add(Order(business_id=bid, conversation_id=conv, channel="telegram", total=300, status=status,
                        created_at=NOW_UTC - timedelta(days=days)))
        s.commit()
    assert _ids(bid, "ordered") == {old, fresh}
    assert _ids(bid, "lapsed_order", "60") == {old}
    assert _ids(bid, "no_order") == {cancelled, never}  # a cancelled order is no order
    with db.new_session() as s:  # an order on its way: not «давно не заказывали»
        s.add(Order(business_id=bid, conversation_id=old, channel="telegram", total=300, status="sent", created_at=NOW_UTC))
        s.commit()
    assert _ids(bid, "lapsed_order", "60") == set()
    with db.new_session() as s:
        item, error = broadcasts.start(s, s.get(Business, bid), "Вода со скидкой до пятницы", "", "no_order", "",
                                       get_pack("water"), NOW_UTC)
        assert error == "" and item.total == 2
        assert broadcasts.segment_label(Broadcast(segment="lapsed_order", segment_arg="60"), get_pack("water")) == \
            "Давно не заказывали 60+ дней"


def test_a_hotels_visits_are_its_stays(engine):
    bid, (stayed, ahead, both, never) = _company("hotel")
    groups = broadcasts.segments_for(get_pack("hotel"))
    assert groups == {"all": "Все, кто писал", "visited": "Были у нас", "lapsed": "Давно не были",
                      "no_booking": "Писали, но не забронировали"}
    with db.new_session() as s:
        room = s.exec(select(Staff).where(Staff.business_id == bid)).first()
        for conv, day in ((stayed, TODAY - timedelta(days=100)), (ahead, TODAY + timedelta(days=10)),
                          (both, TODAY - timedelta(days=100)), (both, TODAY + timedelta(days=3))):
            s.add(Stay(business_id=bid, staff_id=room.id, room_name=room.name, check_in=day, check_out=day + timedelta(days=2),
                       conversation_id=conv, channel="telegram"))
        s.commit()
    assert _ids(bid, "visited") == {stayed, both}
    assert _ids(bid, "lapsed", "60") == {stayed}  # «both» is coming again
    assert _ids(bid, "no_booking") == {never}


def test_a_cafe_has_both_and_the_page_speaks_the_spheres_words(engine, settings, rt):
    groups = broadcasts.segments_for(get_pack("restaurant"))
    assert groups["no_booking"] == "Писали, но не забронировали" and "ordered" in groups and "service" in groups
    _company("water")
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "g-water", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
        page = c.get("/panel/broadcasts").text
    assert "Заказывали у нас" in page and "Давно не заказывали" in page and "Писали, но не заказали" in page
    assert "Не заказывали больше, дней" in page and "Услуга" not in page and "чистку зубов" not in page
    assert "Ответьте на это сообщение — оформим заказ." in page
