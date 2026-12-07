"""Independent review of 7 Dec 2026 on «Нерабочие дни» (#355) and the holiday hint (#361, #363)."""

from datetime import date, datetime, time, timedelta, timezone

from joop import db, timeutil
from joop.agent.prompt import build_system_prompt
from joop.models import Booking, Business, Conversation, Slot, Staff
from joop.slots import close_dates, free_on_day, free_slots
from joop.timeutil import read_closed_dates

from .conftest import first_free_slot
from .test_web import client, csrf_of, login  # noqa: F401 - the client fixture


def test_a_range_that_has_begun_is_this_one_not_next_years():
    """On 2 January the owner closes the rest of the break: «01.01–07.01» is this January (finding 1, high)."""
    days, problem = read_closed_dates("01.01–07.01", date(2027, 1, 2))
    assert problem == "" and days[0] == date(2027, 1, 1) and days[-1] == date(2027, 1, 7)
    days, _ = read_closed_dates("24.12–05.01", date(2026, 12, 25))
    assert days[0] == date(2026, 12, 24) and days[-1] == date(2027, 1, 5)
    days, _ = read_closed_dates("01.03–05.03", date(2027, 3, 3))
    assert days[0] == date(2027, 3, 1)
    assert read_closed_dates("01.01–07.01", date(2027, 1, 20))[0][0] == date(2028, 1, 1)  # wholly past: the next one
    assert read_closed_dates("31.12–02.01", date(2026, 11, 4))[0] == [date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 2)]


def test_29_february_without_a_year_is_the_next_leap_day():
    assert read_closed_dates("29.02", date(2026, 11, 4)) == ([date(2028, 2, 29)], "")


def _offered(s, business_id: int, day: date) -> list[Slot]:
    return [sl for sl, _ in free_slots(s, business_id, datetime(2026, 11, 5, 0), days=60) if sl.start.date() == day]


def test_a_group_time_with_someone_in_it_is_not_offered_on_a_closed_date(business):
    """It stays in the table (its two people come or are moved by a person), but nobody else is put in (finding 4)."""
    with db.new_session() as s:
        b = s.get(Business, business.id)
        staff_id = first_free_slot(b.id).staff_id
        day = date(2026, 11, 20)
        s.add(Slot(business_id=b.id, staff_id=staff_id, start=datetime.combine(day, time(10)), duration_min=60, seats=8, taken=2))
        s.commit()
        b.closed_dates = day.isoformat()
        close_dates(s, b, {day})
        s.add(b)
        s.commit()
        assert _offered(s, b.id, day) == []
        assert [sl for sl, _ in free_on_day(s, b.id, day, datetime(2026, 11, 5, 0))] == []


def test_an_altegio_business_does_not_offer_its_closed_dates_either(business):
    """Altegio's schedule stays Altegio's, but the AI and the page do not offer the times Joop holds for a closed date
    (finding 2): the owner closes the day in Altegio when they get to it."""
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.altegio_location_id = "123"
        slot = first_free_slot(b.id)
        day = slot.start.date()
        b.closed_dates = day.isoformat()
        close_dates(s, b, {day})
        s.add(b)
        s.commit()
        assert _offered(s, b.id, day) == []
        assert s.get(Slot, slot.id) is not None  # kept for Altegio's reconcile
        assert _offered(s, b.id, day + timedelta(days=1)) or _offered(s, b.id, day + timedelta(days=2))


def test_the_ai_is_told_the_closed_dates(business):
    """Finding 3: with 31.12–07.01 closed the prompt said nothing, and a request for 1 January was accepted."""
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.closed_dates = "2026-12-31,2027-01-01,2027-01-02"
        conv = Conversation(business_id=b.id, channel="whatsapp", chat_id="x")
        prompt = build_system_prompt(business=b, services=[], staff=[], faqs=[], slots=[],
                                     now_local=datetime(2026, 12, 28, 12, 0), conversation=conv, channel="whatsapp")
        assert "- Нерабочие дни: 31.12.2026–02.01.2027. В эти дни не записывай и не принимай заявки" in prompt
        b.closed_dates = ""
        prompt = build_system_prompt(business=b, services=[], staff=[], faqs=[], slots=[],
                                     now_local=datetime(2026, 12, 28, 12, 0), conversation=conv, channel="whatsapp")
        assert "Нерабочие дни" not in prompt


def test_a_requested_time_on_a_closed_date_is_refused(business):
    from joop.agent.engine import _requested_slot_hint
    from joop.models import Message
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.closed_dates = "2026-11-05"
        conv = Conversation(business_id=b.id, channel="whatsapp", chat_id="y")
        s.add(conv)
        s.commit()
        s.add(Message(business_id=b.id, conversation_id=conv.id, role="customer", text="Запишите завтра в 10:00", created_at=datetime(2026, 11, 4, 17, 0)))
        s.commit()
        slots = [(first_free_slot(b.id), s.get(Staff, first_free_slot(b.id).staff_id))]
        hint = _requested_slot_hint(s, conv, slots, datetime(2026, 11, 4, 23, 0), datetime(2026, 11, 4, 17, 0), b)
        assert "нерабочий день компании: не записывай и не принимай заявку" in hint


def test_close_holiday_does_not_claim_success_when_nothing_was_saved(client, business, monkeypatch):
    """Finding 5: the 60-day cap tripped, yet «Закрыто: …» was shown beside «не сохранены»."""
    monkeypatch.setattr(timeutil, "clock", lambda: datetime(2027, 4, 20, 6, 0, tzinfo=timezone.utc))
    many = ",".join((date(2027, 6, 1) + timedelta(days=i)).isoformat() for i in range(55))
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.closed_dates = many
        s.add(b)
        s.commit()
    login(client)
    page = client.get("/panel").text
    assert "Скоро Майские праздники: 01.05–09.05" in page
    r = client.post("/panel/settings/close-holiday", data={"csrf": csrf_of(page), "first": "2027-05-01"})
    assert "не сохранены" in r.text and "Закрыто: Майские праздники" not in r.text
    with db.new_session() as s:
        assert s.get(Business, business.id).closed_dates == many


def test_a_staff_test_booking_is_not_a_booking_to_move(business):
    """Finding 10: test chats count nowhere (joop/stats.py)."""
    with db.new_session() as s:
        b = s.get(Business, business.id)
        slot = s.get(Slot, first_free_slot(b.id).id)
        conv = Conversation(business_id=b.id, channel="telegram", chat_id="staff1", staff_test=True)
        s.add(conv)
        s.commit()
        slot.taken, slot.status = 1, "booked"
        member = s.get(Staff, slot.staff_id)
        s.add(Booking(business_id=b.id, slot_id=slot.id, staff_id=member.id, staff_name=member.name, start=slot.start,
                      service="Тест", customer_name="Тест", customer_phone="+996700000009", channel="telegram", conversation_id=conv.id))
        s.commit()
        assert close_dates(s, b, {slot.start.date()}) == 0
