"""Staff cancel a room, a car or a hall: the customer hears of it in the chat they booked in, as of a cancelled visit.

Until now the panel and the app freed the dates and said «Гостю сообщите сами»; a guest booked by the AI at night
in Telegram would come to a room that was no longer theirs.
"""

from datetime import date, timedelta

from fastapi.testclient import TestClient

from joop import db, stays
from joop.models import Business, Message, Stay
from joop.web.app import create_app

from .conftest import NOW_UTC, FakeLLM
from .test_mobile import auth, client, sign_in  # noqa: F401  (fixture)
from .test_stays import TODAY, hotel, say, stay
from .test_web import csrf_of


def _hotel_on_telegram():
    b, rooms = hotel()
    with db.new_session() as s:
        row = s.get(Business, b.id)
        row.telegram_bot_token = "123:hotel-bot"
        s.add(row)
        s.commit()
    return b, rooms


def _sent_to(rt, chat):
    return [text for to, text, *_ in rt.tg.sent if to == chat]


def test_the_panel_cancels_a_guest_s_room_and_the_guest_is_told(engine, settings, rt):
    b, rooms = _hotel_on_telegram()
    out = say(b.id, "Стандарт, Алмаз 0555667788", FakeLLM([stay(rooms["Стандартный номер"].id, days_from=1, nights=2)]), "p1")
    sent_before = len(rt.tg.sent)
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = csrf_of(c.get("/login").text)
        c.post("/login", data={"slug": "hotel", "password": "hotel-pass", "csrf": token})
        r = c.post(f"/panel/stays/{out.stay_id}/cancel", data={"csrf": csrf_of(c.get("/panel/stays").text)})
    assert "номер на эти даты снова свободен. Гостю написали в чат." in r.text
    told = _sent_to(rt, "h1")
    assert len(rt.tg.sent) == sent_before + 1
    first, last = TODAY + timedelta(days=1), TODAY + timedelta(days=3)
    assert told[-1] == (f"Ваша бронь «Стандартный номер» на {first:%d.%m.%Y}–{last:%d.%m.%Y} отменена. "
                        "Если хотите выбрать другие даты — напишите сюда.")
    with db.new_session() as s:
        conv_id = s.get(Stay, out.stay_id).conversation_id
        assert told[-1] in [m.text for m in s.query(Message).filter(Message.conversation_id == conv_id)]


def test_the_app_says_whether_the_guest_was_told(client, engine, rt):  # noqa: F811
    b, rooms = _hotel_on_telegram()
    family = rooms["Семейный номер"].id
    in_chat = say(b.id, "Семейный, Алмаз 0555667788", FakeLLM([stay(family)]), "s1", chat="g1").stay_id
    with db.new_session() as s:
        by_hand, _ = stays.book_by_staff(s, s.get(Business, b.id), family, TODAY + timedelta(days=20), TODAY + timedelta(days=22),
                                         2, "Бакыт", "0700112233", TODAY, NOW_UTC)
        s.commit()
        by_hand = by_hand.id
    h = auth(sign_in(client, "hotel", "hotel-pass").json()["token"])
    count = len(rt.tg.sent)
    r = client.post(f"/api/mobile/stays/{in_chat}/cancel", headers=h).json()
    assert r["told"] is True and r["stay"]["status"] == "cancelled" and len(rt.tg.sent) == count + 1
    assert "отменена" in _sent_to(rt, "g1")[-1]
    r = client.post(f"/api/mobile/stays/{in_chat}/cancel", headers=h).json()
    assert r["told"] is False and len(rt.tg.sent) == count + 1  # already cancelled: not told twice
    r = client.post(f"/api/mobile/stays/{by_hand}/cancel", headers=h).json()
    assert r["told"] is False and r["stay"]["status"] == "cancelled" and len(rt.tg.sent) == count + 1  # staff call


def test_a_stay_that_has_begun_is_cancelled_without_a_word(client, engine, rt):  # noqa: F811
    b, rooms = _hotel_on_telegram()
    out = say(b.id, "Стандарт, Алмаз 0555667788", FakeLLM([stay(rooms["Стандартный номер"].id, days_from=1)]), "b1", chat="b1")
    with db.new_session() as s:
        row = s.get(Stay, out.stay_id)
        row.check_in = TODAY - timedelta(days=1)  # the guest arrived yesterday: staff speak to them in person
        s.add(row)
        s.commit()
    count = len(rt.tg.sent)
    h = auth(sign_in(client, "hotel", "hotel-pass").json()["token"])
    r = client.post(f"/api/mobile/stays/{out.stay_id}/cancel", headers=h).json()
    assert r["told"] is False and r["stay"]["status"] == "cancelled" and len(rt.tg.sent) == count


def test_a_hall_is_one_date_a_car_has_its_dates_and_kyrgyz_reads_kyrgyz():
    day = date(2026, 12, 31)
    hall = stays.cancelled_text(Business(name="Той", slug="toi", niche="banquet"),
                                Stay(room_name="Большой зал", check_in=day, check_out=day + timedelta(days=1)), False)
    assert hall == "Ваша бронь «Большой зал» на 31.12.2026 отменена. Если хотите выбрать другую дату — напишите сюда."
    car = stays.cancelled_text(Business(name="Авто", slug="auto", niche="carrental"),
                               Stay(room_name="Toyota Camry", check_in=day, check_out=day + timedelta(days=3)), False)
    assert "«Toyota Camry» на 31.12.2026–03.01.2027 отменена" in car and "другие даты" in car
    ky = stays.cancelled_text(Business(name="Той", slug="toi", niche="banquet"),
                              Stay(room_name="Большой зал", check_in=day, check_out=day + timedelta(days=1)), True)
    assert ky.startswith("«Большой зал» 31.12.2026 брондооңуз жокко чыгарылды.") and "Башка күн керек" in ky
