"""The app writes times in the business's zone, as the panel does, whatever zone the phone is in.

Every UTC time of the app's API comes with its `*_local` twin, the business's wall clock; the account carries
`now_local`, the business's clock now, which the app's «сегодня» and «14:05 today» follow. The business here is
in Tashkent (UTC+5), not Bishkek, so a time turned into Bishkek's or the server's zone would not pass.
"""

from datetime import datetime, timedelta

from sqlmodel import select

from joop import db
from joop.models import Business

from .conftest import NOW_UTC
from .test_mobile import _cafe_with_order_and_request, _handed_off, auth, book, client, sign_in, tomorrow_slots  # noqa: F401
from .test_mobile_deposits import _awaiting

TASHKENT = timedelta(hours=5)


def _in_tashkent(slug="aktish"):
    with db.new_session() as s:
        b = s.exec(select(Business).where(Business.slug == slug)).one()
        b.timezone = "Asia/Tashkent"
        s.add(b)
        s.commit()


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.removesuffix("Z")).replace(microsecond=0)


def _twins(row: dict, key: str):
    """The UTC time and its local twin say the same moment, the twin on Tashkent's clock and without a zone."""
    assert row[key] is not None and row[f"{key}_local"] is not None, (key, row)
    assert not row[f"{key}_local"].endswith("Z")
    assert datetime.fromisoformat(row[f"{key}_local"]) == _utc(row[key]) + TASHKENT, (key, row)


def test_the_account_carries_the_business_s_clock(client, business):
    _in_tashkent()
    data = sign_in(client).json()
    now = NOW_UTC.replace(tzinfo=None) + TASHKENT
    assert data["now_local"] == now.isoformat(timespec="seconds")  # 4 Nov 22:14 in Tashkent, 23:14 in Bishkek
    assert client.get("/api/mobile/me", headers=auth(data["token"])).json()["now_local"] == data["now_local"]


def test_chats_messages_and_requests_come_in_the_business_s_zone(client, business):
    _in_tashkent()
    conv_id = _handed_off("telegram", "501", last_customer_hours_ago=1)
    h = auth(sign_in(client).json()["token"])
    chat = next(c for c in client.get("/api/mobile/conversations", headers=h).json()["conversations"] if c["id"] == conv_id)
    _twins(chat, "last_message_at")
    dialogue = client.get(f"/api/mobile/conversations/{conv_id}", headers=h).json()
    assert dialogue["messages"] and dialogue["ai_paused_until_local"] is None  # not paused: nothing to say
    for m in dialogue["messages"]:
        _twins(m, "created_at")
    leads = client.get("/api/mobile/leads", headers=h).json()["leads"]
    assert leads
    for x in leads:
        _twins(x, "created_at")


def test_a_paused_ai_says_until_when_on_the_business_s_clock(client, business):
    _in_tashkent()
    conv_id = _handed_off("telegram", "502", last_customer_hours_ago=1)
    h = auth(sign_in(client).json()["token"])
    from joop.models import Conversation

    with db.new_session() as s:
        conv = s.get(Conversation, conv_id)
        conv.ai_paused_until = NOW_UTC.replace(tzinfo=None) + timedelta(hours=3)
        s.add(conv)
        s.commit()
    dialogue = client.get(f"/api/mobile/conversations/{conv_id}", headers=h).json()
    _twins(dialogue, "ai_paused_until")
    assert dialogue["ai_paused_until_local"] == "2026-11-05T01:14:00"  # past midnight in Tashkent: «чт, 5 ноя, 01:14»


def test_a_prepayment_deadline_comes_in_the_business_s_zone(client, business):
    _in_tashkent()
    booking = book(business.id, tomorrow_slots(business.id)[0])
    _awaiting(booking, "awaiting")
    h = auth(sign_in(client).json()["token"])
    rows = client.get("/api/mobile/bookings", params={"day": "2026-11-05"}, headers=h).json()["bookings"]
    deposit = next(b for b in rows if b["id"] == booking)["deposit"]
    _twins(deposit, "deadline")


def test_a_cafe_s_orders_come_in_the_business_s_zone(client, business):
    _cafe_with_order_and_request()
    _in_tashkent("navat")
    h = auth(sign_in(client, company="navat", password="cafe-pass-1").json()["token"])
    orders = client.get("/api/mobile/orders", headers=h).json()["orders"]
    assert orders
    for o in orders:
        _twins(o, "created_at")
