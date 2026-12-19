"""The time a customer named is the time that is booked.

The model chooses a time by its number in a list that can be 160 lines long, and it sometimes copies a neighbour's
number. On the demo server on 19 December 2026 «Запишите меня на четверг в 15:00» was answered «Четверг 24.12 в
15:00 у гигиениста Элины Ким» and saved as Wednesday 23.12 15:00; the next customer's Thursday 15:00 was saved as
Friday 25.12 09:00. Only «сегодня», «завтра» and «послезавтра» were read by the code (slots.requested_time, a hint
in the prompt); a weekday or a date was left to the model alone.

Now the code reads the day and the time from the customer's own message. Where the model's reply names that time
and its number points at another, the code books the named time with the person the model chose, or does not book.
Where the reply names the time of the number it chose, the words and the number agree and the choice is the model's.
The prompt is the same as before.
"""

from datetime import date, datetime, timedelta

import pytest
from sqlmodel import select

from joop import db
from joop.agent.engine import _time_the_number_missed, handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Booking, Business, Conversation, Message, Slot, Staff
from joop.slots import named_time

from .conftest import NOW_UTC, FakeLLM

TODAY = date(2026, 11, 4)  # the frozen clock's day in Bishkek: a Wednesday
HYGIENIST = "Элина Ким"


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute)


@pytest.mark.parametrize("text, expected", [
    ("Запишите меня на четверг в 15:00, Айбек, 0555 123 456", at(5, 15)),
    ("Можно во вторник к 9.30?", at(10, 9, 30)),
    ("на понедельник, 14:00", at(9, 14)),
    ("Бейшемби күнү саат 10го жазып коюңузчу", at(5, 10)),
    ("ишемби күнү 11:00дө", at(7, 11)),
    ("ишемби күнү 10:15те", at(7, 10, 15)),  # «15те» is the minutes, not 15:00
    ("Жума күнү эртең менен саат 10го жазып коюңузчу", at(6, 10)),  # «жума күнү» is Friday, «эртең менен» the morning
    ("завтра в 18:00", at(5, 18)),
    ("эртең саат 10до", at(5, 10)),
    ("Запишите на 06.11 в 12:00", at(6, 12)),  # 06.11 is the date, not six minutes past eleven
    ("6 ноября в 12:00", at(6, 12)),
    ("в четверг 05.11 в 15:00", at(5, 15)),  # the weekday and the date are one day
    ("в четверг 5-го в 15:00", at(5, 15)),  # and so are the weekday and the day of the month
    ("Столик на 6 персон на завтра в 19:00", at(5, 19)),  # six guests, not six o'clock
    ("Айбек. Запишите на пятницу в 15:30 0555 123 456", at(6, 15, 30)),  # the phone number does not eat the minutes
    # a greeting, a party and «вчера вечером» do not make the morning an evening
    ("Добрый вечер! Запишите меня на завтра на 9:00, Айбек, 0555 123 456", at(5, 9)),
    ("Я вам вчера вечером писала. Запишите на пятницу в 10:00", at(6, 10)),
    ("детская вечеринка в воскресенье в 11:00", at(8, 11)),
    ("Кечинде жаздым эле, бейшемби күнү саат 10:00го", at(5, 10)),
    # an hour without minutes, where the words leave it no other meaning
    ("в пятницу в 10", at(6, 10)),
    ("послезавтра в 9", at(6, 9)),  # «послезавтра» holds «завтра»: one day, not two
    ("в пятницу в 15 часов", at(6, 15)),
    ("в пятницу в 10 утра, нас двое", at(6, 10)),
    ("на пятницу на 10 утра", at(6, 10)),
    ("в пятницу в 6 вечера", at(6, 18)),
    ("в пятницу в 8 вечера", at(6, 20)),
    ("в пятницу в 2 часа дня", at(6, 14)),
    ("в пятницу в 12 дня", at(6, 12)),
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
    "в четверг в 10 или 11",
    "в четверг 06.11 в 15:00",  # 06.11 is a Friday
    "Запишите в четверг 12 числа в 15:00",  # this Thursday is the 5th
    "в четверг 31-го в 15:00",  # November has 30 days
    "запишите на понедельник, 21-го",  # the 21st is a Saturday, and 21:00 was not said
    "03.11 в 15:00",  # the date has passed
    "в четверг, телефон 0555 10 30 00",  # a phone number is not a time
    "на 23 декабря",  # a date, not 23:00
    "",
    # which week
    "в следующий четверг в 15:00",
    "через 2 недели в четверг в 15:00",
    "на будущей неделе в четверг в 15:00",
    "после праздников в понедельник в 10:00",
    "келээрки бейшемби күнү саат 10го",
    "бир жумадан кийин бейшемби күнү саат 10го",
    # «not», and words that look like a day
    "не завтра, а в пт в 15:00",
    "Не вечером, а утром: в пятницу в 9:00",
    "бейшемби эмес, жума күнү саат 15:00дө",
    "жума эмес, ишемби күнү 10:15те",
    "бүгүн эмес, жума күнү саат 15:00дө келем",
    "беишемби күнү саат 10го",  # a typo of «бейшемби» is not «ишемби», Saturday
    "Можно столик на завтрак на 10:00?",  # breakfast, not tomorrow
    "Запишите на после завтра в 15:00",  # the day after tomorrow in two words: not tomorrow
    # a limit, a range or a time that is not the visit's
    "В пятницу с 14 до 16 могу",
    "Я работаю до 16:00, запишите на пятницу после работы",
    "Запишите в пятницу в любое время после 15:00",
    "в пятницу до 18:00 успею?",
    "в пятницу около 15:00",
    "У меня самолёт в четверг в 15:00, можно до этого, утром?",
    # a number that is not an hour
    "Столик на 10 на завтра",  # ten guests
    "Столик на 8 на пятницу вечером",
    "Массаж на завтра, на 20 минут",
    "Сауна на завтра вечером на 2 часа",
    "Караоке в пятницу вечером на 3 часа, нас 6 человек",
    "Забронируйте номер с завтра на 10 дней",
    "на завтра на 2 дня",  # two days, not two in the afternoon
    "сертификат на 10 000 сом, приду завтра",
    "депозит на 20 000, столик на завтра",
    "на 15% скидку завтра можно?",
    "завтра приду в филиал в 7 микрорайоне",
    "ребёнок в 10 классе, запишите на завтра",
    "на 8 зуб, на завтра",
    "Запишите на понедельник 9-го, ближе к обеду",
    # an hour that may be the morning or the evening
    "в четверг в 3",
    "Запишите в пятницу в 7, после работы",
    "в пятницу в 8",
    "в пятницу в 6:00 вечера",  # minutes are never moved by a word: 06:00 is no working time, so nothing is read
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


def test_the_working_hours_in_the_reply_do_not_hide_the_time_it_names(business):
    """The reply names the customer's time and the clinic's hours: 09:00 and 18:00 are not the booking's time."""
    reply = "Пятница 06.11 в 15:00 у Элины Ким. Мы работаем с 09:00 до 18:00, ждём вас."
    llm = FakeLLM([proposes(slot_at(business, THURSDAY_15), reply)])

    run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    assert [b.start for b in bookings()] == [FRIDAY_15]


def test_a_named_time_that_is_not_free_is_not_swapped_for_another(business):
    """Friday 15:00 is taken and the reply says Friday 15:00: what the model said cannot be saved, and Thursday was
    not asked for, so nothing is booked and the customer chooses."""
    thursday, friday = slot_at(business, THURSDAY_15), slot_at(business, FRIDAY_15)
    with db.new_session() as s:
        s.get(Slot, friday.id).status = "booked"
        s.commit()
    llm = FakeLLM([proposes(thursday, "Записала вас на пятницу 06.11 в 15:00 к Элине Ким.")])

    outcome = run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    assert bookings() == [] and outcome.booking_id is None
    assert status(thursday) == "free"
    assert outcome.reply.startswith("Извините, это время уже занято. Свободно:")
    assert HYGIENIST in outcome.reply  # the other times of the same person


# --- where the code leaves the model's choice alone ---------------------------------------------------------------
# The check repairs a number that contradicts the model's own words. It does not overrule how the model read the
# request: the code's reading of a message is simpler than the model's, and a refusal it got wrong costs a customer.


def test_a_reply_that_names_the_time_it_chose_is_the_models_own_choice(business):
    """Asked for Friday, the model says Thursday and chooses Thursday: its words and its number agree. The customer
    reads «четверг 05.11» and can object; the code does not guess which of the two readings is right."""
    llm = FakeLLM([proposes(slot_at(business, THURSDAY_15), "Записала вас на четверг 05.11 в 15:00 к Элине Ким.")])

    outcome = run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    assert [b.start for b in bookings()] == [THURSDAY_15]
    assert "четверг 05.11 в 15:00" in outcome.reply and "06.11" not in outcome.reply  # the reply says what was saved


def test_a_reply_that_names_both_times_is_left_alone(business):
    """«В 15:00 занято, записала на 16:00»: the reply names the customer's time and the chosen one, so it is not a
    slip of the number."""
    reply = "В пятницу 06.11 в 15:00 занято, записала вас на пятницу в 16:00 к Элине Ким."
    llm = FakeLLM([proposes(slot_at(business, FRIDAY_16), reply)])

    run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    assert [b.start for b in bookings()] == [FRIDAY_16]


def test_an_offer_of_another_day_that_the_customer_accepted_stands(business):
    """Friday 15:00 is taken, Saturday 15:00 is offered and accepted. The reply names both days, so Friday is not what
    the model means to book."""
    friday, saturday = slot_at(business, FRIDAY_15), datetime(2026, 11, 7, 15)
    with db.new_session() as s:
        s.get(Slot, friday.id).status = "booked"
        s.commit()
    llm = FakeLLM([
        AgentReply("В пятницу в 15:00 занято. Могу предложить субботу 07.11 в 15:00. Подойдёт?"),
        proposes(slot_at(business, saturday), "В пятницу мест не было, поэтому записала вас на субботу 07.11 в 15:00 к Элине Ким."),
    ])
    run(business, tg("Здравствуйте, хочу на чистку в пятницу в 15:00", "1"), llm)

    run(business, tg("Да, подойдёт. Айбек, 0555 123 456", "2"), llm)

    assert [b.start for b in bookings()] == [saturday]


def test_a_day_later_asked_in_words_the_code_does_not_read_stands(business):
    """«На день позже» names no day the code reads; the reply «вместо пятницы … на субботу» names two."""
    saturday = datetime(2026, 11, 7, 15)
    llm = FakeLLM([
        AgentReply("На пятницу 06.11 в 15:00 есть окно. Как вас зовут и какой у вас номер?"),
        proposes(slot_at(business, saturday), "Вместо пятницы записала вас на субботу 07.11 в 15:00 к Элине Ким."),
    ])
    run(business, tg("Здравствуйте, хочу на чистку в пятницу в 15:00", "1"), llm)

    run(business, tg("Ой, а можно на день позже? Айбек, 0555 123 456", "2"), llm)

    assert [b.start for b in bookings()] == [saturday]


def test_a_message_that_came_while_the_model_was_thinking_is_not_the_one_answered(business):
    """The check reads the message this reply answers. One that came a minute later is answered by its own reply."""
    run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), FakeLLM([AgentReply("Секунду.")]))
    with db.new_session() as s:
        asked = s.exec(select(Message).where(Message.role == "customer")).one()
        s.add(Message(business_id=asked.business_id, conversation_id=asked.conversation_id, role="customer",
                      text="А в субботу можно?", created_at=NOW_UTC + timedelta(minutes=1)))
        s.commit()

        missed = _time_the_number_missed(s, s.get(Business, business.id), s.get(Conversation, asked.conversation_id),
                                         "Записала вас на пятницу 06.11 в 15:00 к Элине Ким.", THURSDAY_15, NOW_UTC)

    assert missed == FRIDAY_15


SATURDAY_15 = datetime(2026, 11, 7, 15)


@pytest.mark.parametrize("reply, chosen, expected", [
    # the reply names Friday 15:00 and nothing else of a booking: the number is the slip
    ("Пятница 06.11 в 15:00 у Элины Ким. Ждём вас.", THURSDAY_15, FRIDAY_15),
    ("Записала вас на пятницу в 15:00.", THURSDAY_15, FRIDAY_15),  # the weekday alone
    ("Записала вас на 06.11 в 15:00.", THURSDAY_15, FRIDAY_15),  # the date alone
    ("Жума күнү, 06.11, саат 15:00гө жаздым.", THURSDAY_15, FRIDAY_15),
    ("Записала вас на пятницу 06.11 в 15:00. Мы работаем с 09:00 до 18:00.", THURSDAY_15, FRIDAY_15),
    # the reply names what the model chose, or names nothing
    ("Записала вас на пятницу 06.11 в 15:00. Мы работаем с 09:00 до 18:00.", datetime(2026, 11, 6, 9), None),
    ("Записала вас на четверг 05.11 в 15:00.", THURSDAY_15, None),
    ("Записала вас на завтра в 15:00.", THURSDAY_15, None),  # «завтра» is Thursday
    ("В пятницу в 15:00 занято, записала вас на субботу 07.11 в 15:00.", SATURDAY_15, None),
    ("Жума күнү бош эмес, ишемби күнү саат 15:00гө жаздым.", SATURDAY_15, None),
    ("Записала вас на пятницу в 16:00.", FRIDAY_16, None),
    ("Записала вас. Ждём!", THURSDAY_15, None),
    ("Записала вас на пятницу 06.11 в 15:00.", FRIDAY_15, None),  # the number fits
])
def test_the_reply_decides_whether_the_number_is_a_slip(business, reply, chosen, expected):
    run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), FakeLLM([AgentReply("Секунду.")]))

    with db.new_session() as s:
        conv = s.exec(select(Conversation)).one()
        assert _time_the_number_missed(s, s.get(Business, business.id), conv, reply, chosen, NOW_UTC) == expected


# --- the time that replaces the number is one the model was offered ----------------------------------------------


def test_the_named_time_on_a_closed_day_is_not_booked(business):
    """Friday is closed after its times were made: the list the model sees has no Friday, and neither has the repair."""
    with db.new_session() as s:
        s.get(Business, business.id).closed_dates = "2026-11-06"
        s.commit()
    llm = FakeLLM([proposes(slot_at(business, THURSDAY_15), "Записала вас на пятницу 06.11 в 15:00 к Элине Ким.")])

    outcome = run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    assert bookings() == [] and outcome.reply.startswith("Извините, это время уже занято.")
    assert "06.11" not in outcome.reply  # and no other time of the closed day is offered


def test_the_named_time_that_starts_too_soon_is_not_booked(business):
    """At 08:40 a visit at 09:00 is inside the hour the clinic needs: it is not offered and not booked by the repair."""
    morning = datetime(2026, 11, 5, 2, 40)  # 08:40 in Bishkek on Thursday
    today_9, today_10 = datetime(2026, 11, 5, 9), datetime(2026, 11, 5, 10)
    llm = FakeLLM([proposes(slot_at(business, today_10), "Записала вас на сегодня, 05.11, в 09:00 к Элине Ким.")])

    with db.new_session() as s:
        incoming = tg("Запишите на сегодня на 9:00, Айбек, 0555 123 456", "1")
        outcome = handle_incoming(s, s.get(Business, business.id), incoming, lambda: llm, morning)
        s.commit()

    assert bookings() == [] and status(slot_at(business, today_9)) == "free"
    assert outcome.reply.startswith("Извините, это время уже занято.")


def test_the_other_free_times_of_the_named_day_come_first(business):
    """Friday 15:00 is taken: the customer asked for Friday, so Friday's free times are offered before Thursday's."""
    with db.new_session() as s:
        s.get(Slot, slot_at(business, FRIDAY_15).id).status = "booked"
        s.commit()
    llm = FakeLLM([proposes(slot_at(business, THURSDAY_15), "Записала вас на пятницу 06.11 в 15:00 к Элине Ким.")])

    outcome = run(business, tg("Запишите меня на пятницу в 15:00, Айбек, 0555 123 456", "1"), llm)

    assert "Свободно: Пт 06.11 09:00 (Элина Ким)" in outcome.reply and "05.11" not in outcome.reply


def test_a_time_in_the_message_that_is_not_the_request_changes_nothing(business):
    """«Вчера звонила в 15:00» is not the time of the visit. The code reads «пятница» and «15:00» as one request, the
    model does not, and its reply names 10:00: the booking is the model's."""
    friday_10 = datetime(2026, 11, 6, 10)
    llm = FakeLLM([proposes(slot_at(business, friday_10), "Записала вас на пятницу 06.11 в 10:00 к Элине Ким.")])
    text = "Вчера звонила в 15:00, никто не ответил. Запишите на пятницу утром, Айбек, 0555 123 456"
    assert named_time(text, TODAY) == FRIDAY_15  # the simple reading, and why the reply has to agree with it

    run(business, tg(text, "1"), llm)

    assert [b.start for b in bookings()] == [friday_10]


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
