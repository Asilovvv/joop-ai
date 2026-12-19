"""The time a customer named is the time that is booked.

The model chooses a time by its number in a list that can be 160 lines long, and it sometimes copies a neighbour's
number. On the demo server on 19 December 2026 «Запишите меня на четверг в 15:00» was answered «Четверг 24.12 в
15:00 у гигиениста Элины Ким» and saved as Wednesday 23.12 15:00; the next customer's Thursday 15:00 was saved as
Friday 25.12 09:00. Only «сегодня», «завтра» and «послезавтра» were read by the code (slots.requested_time, a hint
in the prompt); a weekday or a date was left to the model alone.

Now the code reads the day and the time from the customer's own message and books that time with the person the
model chose, or does not book. The prompt is the same as before.
"""

from datetime import date, datetime

import pytest
from sqlmodel import select

from joop import db
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Booking, Business, Slot, Staff
from joop.slots import named_time

from .conftest import NOW_UTC, FakeLLM

TODAY = date(2026, 11, 4)  # the frozen clock's day in Bishkek: a Wednesday
HYGIENIST = "Элина Ким"


@pytest.mark.parametrize("text, expected", [
    ("Запишите меня на четверг в 15:00, Айбек, 0555 123 456", datetime(2026, 11, 5, 15, 0)),
    ("в пятницу в 10", datetime(2026, 11, 6, 10, 0)),
    ("Можно во вторник к 9.30?", datetime(2026, 11, 10, 9, 30)),
    ("на понедельник, 14:00", datetime(2026, 11, 9, 14, 0)),
    ("Бейшемби күнү саат 10го жазып коюңузчу", datetime(2026, 11, 5, 10, 0)),
    ("ишемби күнү 11:00дө", datetime(2026, 11, 7, 11, 0)),
    ("жума эмес, ишемби күнү 10:15те", datetime(2026, 11, 7, 10, 15)),  # «15те» is the minutes, not 15:00
    ("завтра в 18:00", datetime(2026, 11, 5, 18, 0)),
    ("эртең саат 10до", datetime(2026, 11, 5, 10, 0)),
    ("послезавтра в 9", datetime(2026, 11, 6, 9, 0)),  # «послезавтра» holds «завтра»: one day, not two
    ("Запишите на 06.11 в 12:00", datetime(2026, 11, 6, 12, 0)),  # 06.11 is the date, not six minutes past eleven
    ("6 ноября в 12:00", datetime(2026, 11, 6, 12, 0)),
    ("в четверг 05.11 в 15:00", datetime(2026, 11, 5, 15, 0)),  # the weekday and the date are one day
    ("в пятницу в 6 вечера", datetime(2026, 11, 6, 18, 0)),
    ("в пятницу в 2 часа дня", datetime(2026, 11, 6, 14, 0)),
    ("Столик на 6 персон на завтра в 19:00", datetime(2026, 11, 5, 19, 0)),  # six guests, not six o'clock
])
def test_one_day_and_one_time_are_read(text, expected):
    assert named_time(text, TODAY) == expected


@pytest.mark.parametrize("text", [
    "Запишите меня, Айбек, 0555 123 456",  # no day and no time
    "в четверг",  # no time
    "в 15:00",  # no day
    "в среду в 15:00",  # said on a Wednesday: this one or the next
    "в четверг или в пятницу в 15:00",  # two days
    "в четверг в 15:00 или в 16:00",  # two times
    "в следующий четверг в 15:00",  # which week
    "в четверг 06.11 в 15:00",  # 06.11 is a Friday
    "03.11 в 15:00",  # the date has passed
    "в четверг, телефон 0555 10 30 00",  # a phone number is not a time
    "в четверг в 3",  # 03:00: nobody works then, and «в 3» is more likely 15:00
    "на 23 декабря",  # a date, not 23:00
    "",
])
def test_what_leaves_a_choice_is_not_read(text):
    assert named_time(text, TODAY) is None


def test_a_date_after_the_new_year_is_next_year():
    assert named_time("05.01 в 10:00", date(2026, 12, 28)) == datetime(2027, 1, 5, 10, 0)


# --- the booking --------------------------------------------------------------------------------------------------


def tg(text, ext, chat="1001", name="Айбек"):
    return IncomingMessage("telegram", chat, "text", text, name, f"tg:{chat}:{ext}")


def run(business, incoming, llm):
    with db.new_session() as s:
        outcome = handle_incoming(s, s.get(Business, business.id), incoming, lambda: llm, NOW_UTC)
        s.commit()
        return outcome


def slot_at(business, when: datetime, staff: str = HYGIENIST) -> Slot:
    with db.new_session() as s:
        return s.exec(select(Slot).join(Staff, Staff.id == Slot.staff_id).where(
            Slot.business_id == business.id, Staff.name == staff, Slot.start == when)).one()


def status(slot: Slot) -> str:
    with db.new_session() as s:
        return s.get(Slot, slot.id).status


def bookings() -> list[Booking]:
    with db.new_session() as s:
        return list(s.exec(select(Booking)).all())


THURSDAY_15, FRIDAY_15, FRIDAY_16 = datetime(2026, 11, 5, 15), datetime(2026, 11, 6, 15), datetime(2026, 11, 6, 16)


def proposes(slot: Slot, reply: str) -> AgentReply:
    return AgentReply(reply, booking={"slot_id": slot.id, "name": "Айбек", "phone": "0555 123 456",
                                      "service": "Профессиональная чистка"})


def test_a_neighbours_number_is_replaced_by_the_time_the_customer_named(business):
    """The words are right and the number is a day early, as on the demo server."""
    thursday, friday = slot_at(business, THURSDAY_15), slot_at(business, FRIDAY_15)
    llm = FakeLLM([proposes(thursday, "Спасибо, Айбек! Пятница 06.11 в 15:00 у гигиениста Элины Ким. Ждём вас.")])

    outcome = run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    [booking] = bookings()
    assert (booking.start, booking.staff_name, booking.slot_id) == (FRIDAY_15, HYGIENIST, friday.id)
    assert (status(friday), status(thursday)) == ("booked", "free")
    assert outcome.reply.endswith("Ваша запись: Пт 06.11 15:00, Элина Ким.")
    assert "05.11" not in outcome.reply
    assert "Пт 06.11 15:00" in outcome.admin_notes[0]  # staff read the time that was saved


def test_words_that_follow_the_wrong_number_are_replaced_too(business):
    """The model wrote the neighbour's time into the reply as well: the sentence goes, the saved time is said."""
    llm = FakeLLM([proposes(slot_at(business, THURSDAY_15), "Записала вас на четверг 05.11 в 15:00 к Элине Ким.")])

    outcome = run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    assert [b.start for b in bookings()] == [FRIDAY_15]
    assert "05.11" not in outcome.reply and outcome.reply.endswith("Ваша запись: Пт 06.11 15:00, Элина Ким.")


def test_a_named_time_that_is_not_free_is_not_swapped_for_another(business):
    """Friday 15:00 is taken. The customer did not ask for Thursday, so nothing is booked and they choose."""
    thursday, friday = slot_at(business, THURSDAY_15), slot_at(business, FRIDAY_15)
    with db.new_session() as s:
        s.get(Slot, friday.id).status = "booked"
        s.commit()
    llm = FakeLLM([proposes(thursday, "Записала вас на четверг 05.11 в 15:00 к Элине Ким.")])

    outcome = run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    assert bookings() == [] and outcome.booking_id is None
    assert status(thursday) == "free"
    assert outcome.reply.startswith("Извините, это время уже занято. Свободно:")
    assert HYGIENIST in outcome.reply  # the other times of the same person


def test_the_same_time_with_another_person_is_the_models_choice(business):
    """The code checks the day and the time. Who does the work is the model's reading of the service."""
    therapist = slot_at(business, FRIDAY_15, staff="Айгерим Садыкова")
    llm = FakeLLM([proposes(therapist, "Записала вас на пятницу 06.11 в 15:00 к Айгерим Садыковой.")])

    run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    assert [(b.start, b.staff_name) for b in bookings()] == [(FRIDAY_15, "Айгерим Садыкова")]


def test_a_time_named_in_an_earlier_message_counts_when_the_reply_repeats_it(business):
    """The day and time came first, the name and phone in the next message: the same wrong number, the same repair."""
    llm = FakeLLM([
        AgentReply("На пятницу 06.11 в 15:00 есть окно у Элины Ким. Как вас зовут и какой у вас номер?"),
        proposes(slot_at(business, THURSDAY_15), "Спасибо, Айбек! Чистка в пятницу 06.11 в 15:00 у Элины Ким. Ждём вас."),
    ])
    run(business, tg("Здравствуйте, хочу на чистку в пятницу в 15:00", "1"), llm)

    outcome = run(business, tg("Айбек, 0555 123 456", "2"), llm)

    assert [b.start for b in bookings()] == [FRIDAY_15]
    assert outcome.reply.endswith("Ваша запись: Пт 06.11 15:00, Элина Ким.")


def test_an_earlier_time_does_not_count_when_the_reply_names_another(business):
    """15:00 was asked, 16:00 was offered and accepted: the reply names 16:00, so the earlier words decide nothing."""
    llm = FakeLLM([
        AgentReply("В пятницу в 15:00 занято, есть 16:00. Подойдёт?"),
        proposes(slot_at(business, FRIDAY_16), "Записала вас на пятницу 06.11 в 16:00 к Элине Ким."),
    ])
    run(business, tg("Здравствуйте, хочу на чистку в пятницу в 15:00", "1"), llm)

    run(business, tg("Да, подойдёт. Айбек, 0555 123 456", "2"), llm)

    assert [b.start for b in bookings()] == [FRIDAY_16]


def test_a_new_time_without_a_day_is_the_customers_new_choice(business):
    """«Давайте в 16:00» after «в пятницу в 15:00»: the code does not hold the customer to the first time."""
    llm = FakeLLM([
        AgentReply("На пятницу 06.11 в 15:00 есть окно. Как вас зовут и какой у вас номер?"),
        proposes(slot_at(business, FRIDAY_16), "Записала вас на пятницу 06.11 в 16:00 к Элине Ким."),
    ])
    run(business, tg("Здравствуйте, хочу на чистку в пятницу в 15:00", "1"), llm)

    run(business, tg("Нет, давайте лучше в 16:00. Айбек, 0555 123 456", "2"), llm)

    assert [b.start for b in bookings()] == [FRIDAY_16]


def test_the_prompt_is_the_same_as_before(business):
    """The check works after the model has answered. A weekday puts no line into the prompt, so the evaluation's
    prompts stay as they were (eval.prompt_hashes)."""
    llm = FakeLLM([AgentReply("На пятницу в 15:00 есть окно. Как вас зовут?")])

    run(business, tg("Хочу на чистку в пятницу в 15:00", "1"), llm)

    assert "Клиент сам назвал время" not in llm.calls[0]["system"]
