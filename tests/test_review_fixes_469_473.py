"""Fixes from the independent review of #427, #435, #436, #469 and #473: staff cancels of visits and stays.

- Two quick cancels of one stay (two taps, the app and the panel at once) told the guest twice: a stay is cancelled
  atomically now, as a visit always was.
- A visit kept in Altegio was cancelled in Joop only, and the customer was told it was cancelled while Altegio still
  held it: it is cancelled in Altegio, as it is moved there.
- The waiting list could be offered a time taken while the cancelled customer's message was on its way: the waiting
  list hears first, as after a move.
- «написать ему из Joop сейчас нельзя» was said of a visit already over or a stay begun, where nobody is to be told.
"""

import threading
from datetime import timedelta

from fastapi.testclient import TestClient

from joop import db
from joop import stays as stays_mod
from joop.models import Booking, Business, Conversation, Slot, Stay, WaitlistEntry
from joop.slots import claim_slot
from joop.timeutil import local_now
from joop.web.app import create_app

from . import conftest
from .conftest import NOW_UTC, FakeLLM
from .test_mobile import _chat_booking, auth, book, client, sign_in, tomorrow_slots  # noqa: F401  (fixture)
from .test_stays import TODAY, hotel, say, stay
from .test_web import csrf_of, login


def _hotel_on_telegram():
    b, rooms = hotel()
    with db.new_session() as s:
        row = s.get(Business, b.id)
        row.telegram_bot_token = "123:hotel-bot"
        s.add(row)
        s.commit()
    return b, rooms


def _cancel_notes(rt, chat):
    return [text for to, text, *_ in rt.tg.sent if to == chat and "отменен" in text]


def test_two_quick_cancels_of_a_stay_tell_the_guest_once(client, engine, rt, monkeypatch):  # noqa: F811
    b, rooms = _hotel_on_telegram()
    sid = say(b.id, "Стандарт, Алмаз 0555667788", FakeLLM([stay(rooms["Стандартный номер"].id, days_from=1, nights=2)]),
              "r1", chat="g7").stay_id
    h = auth(sign_in(client, "hotel", "hotel-pass").json()["token"])
    real, gate = stays_mod.cancel, threading.Barrier(2, timeout=10)

    def cancel_once_both_have_read(s, st):
        gate.wait()  # both presses have read the stay as «booked»
        return real(s, st)

    monkeypatch.setattr(stays_mod, "cancel", cancel_once_both_have_read)
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(client.post(f"/api/mobile/stays/{sid}/cancel", headers=h).json()))
               for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    conftest.LOCKED_SENDS.clear()  # the other press's own write, not the code under test
    assert sorted(a["told"] for a in answers) == [False, True] and {a["stay"]["status"] for a in answers} == {"cancelled"}
    assert len(_cancel_notes(rt, "g7")) == 1
    assert [a["tell_yourself"] for a in answers] == [False, False]  # the second press: nothing left to tell anyone


def test_a_visit_kept_in_altegio_is_cancelled_there(client, business, rt):  # noqa: F811
    bid = _chat_booking(business.id, tomorrow_slots(business.id)[0])
    with db.new_session() as s:
        row = s.get(Booking, bid)
        row.external_id = "555001"
        s.add(row)
        s.commit()
    h = auth(sign_in(client).json()["token"])
    r = client.post(f"/api/mobile/bookings/{bid}/cancel", headers=h)
    assert r.status_code == 409 and r.json()["error"] == "Запись есть в Altegio: отмените её там, Joop подхватит изменение."
    page = client.post(f"/panel/bookings/{bid}/cancel", data={"csrf": login(client)})
    assert "Запись есть в Altegio: отмените её там" in page.text
    with db.new_session() as s:
        assert s.get(Booking, bid).status == "booked"  # Joop keeps it until Altegio's sync says otherwise
    assert rt.tg.sent == []


def test_the_waiting_list_hears_of_the_time_before_the_customer_is_told(client, business, rt):  # noqa: F811
    slot = tomorrow_slots(business.id)[0]
    bid = _chat_booking(business.id, slot)
    with db.new_session() as s:
        conv = Conversation(business_id=business.id, channel="telegram", chat_id="7777", customer_name="Ждёт")
        s.add(conv)
        s.flush()
        s.add(WaitlistEntry(business_id=business.id, conversation_id=conv.id, day=slot.start.date(), channel="telegram",
                            chat_id="7777", created_at=NOW_UTC))
        s.commit()
    real_send, when_offered = rt.tg.send_text, []

    def send(chat_id, text, **kw):
        if chat_id == "7777":
            with db.new_session() as other:
                when_offered.append(other.get(Slot, slot.id).status)
        ok = real_send(chat_id, text, **kw)
        if chat_id == "9001":  # while the cancelled customer's message is on its way, another chat takes the time
            with db.new_session() as other:
                assert claim_slot(other, slot.id)
                other.commit()
        return ok

    rt.tg.send_text = send
    h = auth(sign_in(client).json()["token"])
    r = client.post(f"/api/mobile/bookings/{bid}/cancel", headers=h).json()
    assert r["waitlist_offered"] == 1 and r["told"] is True
    assert when_offered == ["free"]  # offered while it was free
    chats = [to for to, *_ in rt.tg.sent]
    assert chats.index("7777") < chats.index("9001")


def test_a_visit_already_over_is_cancelled_with_nothing_left_to_tell(client, business, rt):  # noqa: F811
    bid = _chat_booking(business.id, tomorrow_slots(business.id)[0])
    with db.new_session() as s:
        row = s.get(Booking, bid)
        row.start = local_now(business.timezone).replace(tzinfo=None) - timedelta(hours=1)  # this evening's no-show
        s.add(row)
        s.commit()
    page = client.post(f"/panel/bookings/{bid}/cancel", data={"csrf": login(client)})
    assert "Запись отменена, время снова свободно." in page.text
    assert "Сообщите клиенту сами" not in page.text and "написали в чат" not in page.text and rt.tg.sent == []


def test_the_app_says_staff_should_tell_only_of_a_visit_ahead_nobody_could_write_to(client, business, rt):  # noqa: F811
    slots = tomorrow_slots(business.id)
    by_hand = book(business.id, slots[1], name="Бакыт", channel="")
    past = _chat_booking(business.id, slots[0])
    with db.new_session() as s:
        row = s.get(Booking, past)
        row.start = local_now(business.timezone).replace(tzinfo=None) - timedelta(hours=1)
        s.add(row)
        s.commit()
    h = auth(sign_in(client).json()["token"])
    r = client.post(f"/api/mobile/bookings/{by_hand}/cancel", headers=h).json()
    assert (r["told"], r["tell_yourself"]) == (False, True)
    r = client.post(f"/api/mobile/bookings/{past}/cancel", headers=h).json()
    assert (r["told"], r["tell_yourself"]) == (False, False)


def test_a_stay_begun_or_booked_by_phone_words_what_is_left_to_do(client, engine, settings, rt):  # noqa: F811
    b, rooms = _hotel_on_telegram()
    std = rooms["Стандартный номер"].id
    begun = say(b.id, "Стандарт, Алмаз 0555667788", FakeLLM([stay(std, days_from=1)]), "b1", chat="b1").stay_id
    with db.new_session() as s:
        row = s.get(Stay, begun)
        row.check_in = TODAY - timedelta(days=1)
        s.add(row)
        by_phone, _ = stays_mod.book_by_staff(s, s.get(Business, b.id), std, TODAY + timedelta(days=20), TODAY + timedelta(days=22),
                                              2, "Бакыт", "0700112233", TODAY, NOW_UTC)
        s.commit()
        by_phone = by_phone.id
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = csrf_of(c.get("/login").text)
        c.post("/login", data={"slug": "hotel", "password": "hotel-pass", "csrf": token})
        r = c.post(f"/panel/stays/{begun}/cancel", data={"csrf": csrf_of(c.get("/panel/stays").text)})
        assert "номер на эти даты снова свободен." in r.text and "сообщите сами" not in r.text and "написали" not in r.text
        r = c.post(f"/panel/stays/{by_phone}/cancel", data={"csrf": csrf_of(c.get("/panel/stays").text)})
        assert "Гостю сообщите сами: написать из Joop сейчас нельзя." in r.text
    assert rt.tg.sent == []
