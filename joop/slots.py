"""Time slots: creating them, listing free ones, claiming one for a booking."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from sqlalchemy import case, update
from sqlmodel import Session, select

from .models import Booking, Business, Slot, Staff
from .stats import not_test
from .timeutil import parse_closed_dates, parse_days_off, parse_hhmm

MAX_GENERATE_DAYS = 62
LEAD_MINUTES = 60  # do not offer slots that start within the next hour
CLOSED = "closed"  # Slot.status: staff closed this time (joop/schedule.py); nothing claims or reopens it by itself


def parse_times(text: str) -> list[time]:
    """'10:00, 11.30 15' -> [10:00, 11:30, 15:00]"""
    result: list[time] = []
    for part in re.split(r"[,;\s]+", text or ""):
        parsed = parse_hhmm(part)
        if parsed is not None and parsed not in result:
            result.append(parsed)
    return sorted(result)


def _existing_starts(session: Session, business_id: int, staff_id: int, day_from: date, day_to: date) -> set[datetime]:
    return {start for start, _ in _existing(session, business_id, staff_id, day_from, day_to)}


def _existing(session: Session, business_id: int, staff_id: int, day_from: date, day_to: date) -> list[tuple[datetime, datetime]]:
    """(start, end) of the person's times on those days, whatever their status."""
    rows = session.exec(
        select(Slot.start, Slot.duration_min).where(
            Slot.business_id == business_id,
            Slot.staff_id == staff_id,
            Slot.start >= datetime.combine(day_from, time.min) - timedelta(days=1),  # a long one from the day before
            Slot.start <= datetime.combine(day_to, time.max),
        )
    ).all()
    return [(start, start + timedelta(minutes=minutes or 60)) for start, minutes in rows]


def seats_for(session: Session, staff_id: int) -> int:
    """Seats in each slot of this resource: its group size for group classes, otherwise one booking."""
    member = session.get(Staff, staff_id)
    return max(1, member.group_size) if member else 1


def add_slots(session: Session, business: Business, staff_id: int, day: date, times: list[time], duration_min: int = 60) -> int:
    seats = seats_for(session, staff_id)
    existing = _existing_starts(session, business.id, staff_id, day, day)
    created = 0
    for t in times:
        start = datetime.combine(day, t)
        if start in existing:
            continue
        session.add(Slot(business_id=business.id, staff_id=staff_id, start=start, duration_min=duration_min, seats=seats))
        created += 1
    return created


def generate_slots(
    session: Session,
    business: Business,
    staff_id: int,
    date_from: date,
    date_to: date,
    start: time,
    end: time,
    step_min: int = 60,
    skip_days_off: bool = True,
) -> int:
    """Create slots every `step_min` minutes between `start` and `end` for each day in the range. A time that would
    overlap one the person already has is skipped: opening again with another length never double-books them."""
    if step_min < 10 or date_to < date_from:
        return 0
    date_to = min(date_to, date_from + timedelta(days=MAX_GENERATE_DAYS))
    days_off = parse_days_off(business.days_off) if skip_days_off else set()
    closed = parse_closed_dates(business.closed_dates)  # a holiday is closed even when the owner opens a whole range
    existing = _existing(session, business.id, staff_id, date_from, date_to)
    seats = seats_for(session, staff_id)
    created = 0
    day = date_from
    while day <= date_to:
        if day.isoweekday() not in days_off and day not in closed:
            current = datetime.combine(day, start)
            day_end = datetime.combine(day, end)
            while current + timedelta(minutes=step_min) <= day_end:
                finish = current + timedelta(minutes=step_min)
                if not any(s < finish and current < e for s, e in existing):
                    session.add(Slot(business_id=business.id, staff_id=staff_id, start=current, duration_min=step_min, seats=seats))
                    created += 1
                current += timedelta(minutes=step_min)
        day += timedelta(days=1)
    return created


def lead_for(business: Business) -> int:
    """How soon a free time may start to be offered: the niche's lead time (Pack.lead_minutes)."""
    from .niches import get_pack

    return get_pack(business.niche).lead_minutes


def free_slots(
    session: Session,
    business_id: int,
    now_local: datetime,
    days: int = 10,
    limit: int = 200,
    staff_id: int | None = None,
    exclude_staff: frozenset[int] = frozenset(),
    lead_minutes: int = LEAD_MINUTES,
    on_day: date | None = None,
) -> list[tuple[Slot, Staff]]:
    query = (
        select(Slot, Staff)
        .join(Staff, Staff.id == Slot.staff_id)
        .where(
            Slot.business_id == business_id,
            Slot.status == "free",
            Staff.active == True,  # noqa: E712
            Slot.start > now_local + timedelta(minutes=lead_minutes),
            Slot.start <= now_local + timedelta(days=days),
        )
    )
    if staff_id is not None:
        query = query.where(Slot.staff_id == staff_id)
    if on_day is not None:  # one day only, before the limit
        query = query.where(Slot.start >= datetime.combine(on_day, time.min), Slot.start < datetime.combine(on_day + timedelta(days=1), time.min))
    if exclude_staff:  # e.g. the sign-up example's people (samples.Hidden.staff), before the limit
        query = query.where(Slot.staff_id.not_in(exclude_staff))
    return _open_days(session, business_id, list(session.exec(query.order_by(Slot.start, Slot.id).limit(limit)).all()))


def _open_days(session: Session, business_id: int, rows: list) -> list:
    """Without the times on the business's closed dates (Business.closed_dates): a time Altegio lists, a group time
    with someone in it, or one opened after the dates were closed stays in the table but is not offered."""
    if not rows:
        return rows
    closed = parse_closed_dates(session.exec(select(Business.closed_dates).where(Business.id == business_id)).first())
    return [r for r in rows if r[0].start.date() not in closed] if closed else rows


def free_on_day(session: Session, business_id: int, day: date, now_local: datetime, staff_id: int | None = None,
                exclude_staff: frozenset[int] | set[int] = frozenset()) -> list[tuple[Slot, Staff]]:
    """The day's free times staff can put a customer into (the panel's and the app's pickers), earliest first.
    No lead time, unlike free_slots: a person at the desk may book a walk-in for ten minutes from now."""
    query = (
        select(Slot, Staff)
        .join(Staff, Staff.id == Slot.staff_id)
        .where(Slot.business_id == business_id, Slot.status == "free", Staff.active == True,  # noqa: E712
               Slot.start >= datetime.combine(day, time.min), Slot.start < datetime.combine(day + timedelta(days=1), time.min),
               Slot.start > now_local)
    )
    if staff_id is not None:
        query = query.where(Slot.staff_id == staff_id)
    if exclude_staff:  # the sign-up example's people are nobody to come to
        query = query.where(Slot.staff_id.not_in(exclude_staff))
    return _open_days(session, business_id, list(session.exec(query.order_by(Slot.start, Staff.name)).all()))


def why_nothing_ahead(session: Session, business_id: int, now_local: datetime, staff_id: int | None = None,
                      exclude_staff: frozenset[int] | set[int] = frozenset(), any_time: bool = False) -> str:
    """Why the pickers of free_on_day are empty on every day, so they can say more than «no free time on this day»:

    «example»   the only people are the sign-up example, and nobody is booked to an example;
    «nobody»    there are no people at all (for a master: her own person is gone);
    «no_times»  the people are real, and none of them has a free time ahead (`any_time`: a time of any kind);
    ""          there is such a time on another day.

    A business straight after sign-up is the first case: without this word «Записать» says «no free time» for every
    day and looks broken, though all it takes is the owner's own people with their times opened."""
    people = select(Staff.id).where(Staff.business_id == business_id, Staff.active == True)  # noqa: E712
    if staff_id is not None:
        people = people.where(Staff.id == staff_id)
    ids = [i for i in session.exec(people).all() if i not in exclude_staff]
    if not ids:
        return "example" if exclude_staff and staff_id is None else "nobody"
    ahead = select(Slot.id).where(Slot.business_id == business_id, Slot.staff_id.in_(ids), Slot.start > now_local)
    if not any_time:
        ahead = ahead.where(Slot.status == "free")
    return "" if session.exec(ahead.limit(1)).first() is not None else "no_times"


def claim_slot(session: Session, slot_id: int, count: int = 1) -> bool:
    """Atomically take `count` seats of a free slot. False if someone took them first.
    The slot turns "booked" when it is full (always, for a one-seat slot)."""
    count = max(1, count)
    result = session.exec(
        update(Slot)
        .where(Slot.id == slot_id, Slot.status == "free", Slot.taken + count <= Slot.seats)
        .values(taken=Slot.taken + count, status=case((Slot.taken + count >= Slot.seats, "booked"), else_="free"))
    )
    return result.rowcount == 1


def release_slot(session: Session, slot_id: int | None, count: int = 1) -> None:
    """Give back seats of a cancelled or moved booking. A time staff closed (joop/schedule.py) stays closed: the
    doctor is still ill after her patients are moved."""
    if slot_id is None:
        return
    session.exec(update(Slot).where(Slot.id == slot_id)
                 .values(taken=case((Slot.taken > count, Slot.taken - count), else_=0),
                         status=case((Slot.status == CLOSED, CLOSED), else_="free")))


def drop_slots(session: Session, slots: list[Slot]) -> None:
    """Delete times nobody is booked into. A cancelled booking keeps its day, hour and specialist in its own columns,
    yet it still points to the time it had, and the database refuses to delete a row another row points to (FOREIGN
    KEY). So the cancelled bookings let go first. Without that, one cancellation was enough to stop the owner from
    removing that specialist (error 500) and to fail Altegio's sync for good once the time was taken there."""
    ids = [slot.id for slot in slots]
    if ids:
        session.exec(update(Booking).where(Booking.slot_id.in_(ids), Booking.status != "booked").values(slot_id=None))
    for slot in slots:
        session.delete(slot)


def seats_needed(slot: Slot, party_size: int) -> int:
    """A group class takes one seat per person; a one-seat slot (doctor, table) is taken whole."""
    return max(1, party_size) if slot.seats > 1 else 1


def seats_left(slot: Slot) -> int:
    return max(0, slot.seats - slot.taken)


def resize_group(session: Session, staff_id: int, group_size: int, now_local: datetime) -> int:
    """Apply a new group size to the future slots of this resource. Returns slots changed."""
    seats = max(1, group_size)
    changed = 0
    for slot in session.exec(select(Slot).where(Slot.staff_id == staff_id, Slot.start > now_local)).all():
        if slot.seats != seats and (slot.status in ("free", CLOSED) or slot.taken):
            slot.seats = max(seats, slot.taken)
            if slot.status != CLOSED:  # a closed class stays closed whatever its size
                slot.status = "booked" if slot.taken >= slot.seats else "free"
            session.add(slot)
            changed += 1
    return changed


# --- the time a customer named in their own words ------------------------------------------------

_DAY_WORDS = (
    (re.compile(r"послезавтра|бүрсүгүнү|бурсугуну", re.I), 2),
    (re.compile(r"завтра|эртең|эртен", re.I), 1),
    (re.compile(r"сегодня|бүгүн|бугун", re.I), 0),
)
_TIMES = (
    re.compile(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b"),  # 18:00, 9.30
    re.compile(r"(?:саат|в|к|на)\s+([01]?\d|2[0-3])\b(?![:.,]?\d)(?!\s*(?:человек|чел|киши|гост|адам|орун|мест))", re.I),
    re.compile(r"\b([01]?\d|2[0-3])\s?-?(?:да|де|до|дө|та|те|то|тө|ге|га|ке|ка|гө|го)\b", re.I),  # 10до, 12де
)

_EVENING = re.compile(r"вечер|кечинде|кечки|кечкурун", re.I)


def requested_time(text: str, today: date) -> datetime | None:
    """'Завтра в 18:00' / 'эртең саат 10до' -> that day and time. None when the day or the time is missing."""
    day = next((today + timedelta(days=shift) for pattern, shift in _DAY_WORDS if pattern.search(text)), None)
    if day is None:
        return None
    for pattern in _TIMES:
        m = pattern.search(text)
        if m:
            hour = int(m.group(1))
            if hour < 12 and _EVENING.search(text):
                hour += 12
            minute = int(m.group(2)) if m.lastindex and m.lastindex >= 2 else 0
            if 7 <= hour <= 23:
                return datetime.combine(day, time(hour, minute))
    return None


# --- the one day and the one time a message names, for the check before a booking is saved --------
# The engine moves a booking on this reading (engine._time_the_number_missed), so it prefers None to a guess: None
# leaves the model's choice as it was, and a wrong time would overrule a choice that was right. What the words leave
# open is not read: a limit («до 16:00», «после работы»), a range, «или», «не завтра», another week, and a number
# that may be ten guests («на 10»), two days («на 2 дня») or seven in the evening («в 7»).

_B, _E = r"(?<![а-яёңөүa-z])", r"(?![а-яёңөүa-z])"  # no letter before, no letter after
_EXACT_DAYS = (  # «послезавтра» holds «завтра»; «завтрак» is breakfast, «эртең менен» is «in the morning»
    (re.compile(_B + r"(?:послезавтра|бүрсүгүнү|бурсугуну)", re.I), 2),
    (re.compile(_B + r"(?:завтра(?!к)|эрте[ңн](?!\s+менен))", re.I), 1),
    (re.compile(_B + r"(?:сегодня|б[үу]г[үу]н)", re.I), 0),
)
_NOT_EXACT = re.compile("|".join((
    # «не завтра», «не в 15:00», «не вечером, а утром»; «бейшемби эмес»
    _B + r"не\s+(?:(?:в|во|на|к)\s+)?(?:сегодня|завтра|послезавтра|понедельник|вторник|сред|четверг|пятниц|суббот|воскресень|"
    r"пн|вт|ср|чт|пт|сб|вс|утр|дн[её]м|вечер|\d)",
    _B + r"эмес" + _E,
    # a limit or a range: «до 16:00», «после работы», «после завтра», «не раньше», «с 14 до 16», «между»
    _B + r"(?:после|раньше|позже|позднее|пораньше|попозже|между)" + _E,
    r"(?<![а-яёңөүa-z\d])до(?!\s+(?:свидания|встречи))" + _E,  # not the «до» of «саат 10до», at ten
    _B + r"с\s+\d",
    # about a time, or a choice of two
    _B + r"(?:около|примерно|приблизительно|где-то|или|либо)" + _E + r"|ближе\s+к|в\s+районе",
    # another week: «в следующий четверг», «через 2 недели», «на будущей неделе», «после праздников»
    _B + r"(?:через|следующ[а-яё]*|будущ[а-яё]*|недел[а-яё]*|праздник[а-яё]*)" + _E,
    # the same in Kyrgyz: after, until, about, between, next, in a week («жума күнү» is Friday and is read)
    _B + r"(?:кийин|чейин|жакын|чамасы[а-яёңөү]*|арасында|келерки|келээрки|кийинки|эмки|жума(?:дан|да|нын|га))" + _E,
)), re.I)
_PHONE_RUN = re.compile(r"(?<![\d:.])\+?\d[\d ()\-]{7,}\d")  # «0555 10 30 00» holds no time; «15:30 0555…» keeps its minutes
_CLOCK_RUN = re.compile(r"\d{1,2}[:.]\d{2}")
_DAY_NUMBER = re.compile(  # «5-го», «12 числа», «5-го декабря», «23-е декабря»
    r"(?<![\d:.,])(\d{1,2})(?:\s*-?\s*го|\s*-\s*е|\s+числа)" + _E + r"(?:\s+(янв|фев|мар|апр|ма[йяе]|июн|июл|авг|сен|окт|ноя|дек))?", re.I)
_MONTH_STARTS = ("янв", "фев", "мар", "апр", "ма", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")
_HOUR_SAID = re.compile(
    _B + r"(в|к|на)\s+([01]?\d|2[0-3])(?![:.,]?\d)(?:\s*(час(?:ов|ам|а)?)" + _E + r")?(?:\s+(утра|дня|вечера)" + _E + r")?", re.I)
_PHRASE_ENDS = re.compile(r"\s*(?:$|[,!?;)\n]|\.(?!\d))")


def _hours_said(text: str) -> set[time]:
    """An hour said without minutes, read only where the words leave it one meaning: «в 6 вечера», «к 9 утра»,
    «в 2 часа дня», «на 10 утра», «в 15 часов», and «в пятницу в 10», where the hour ends the phrase.

    Not read: «на 10» (ten guests), «на 2 дня» (two days), «на 20 минут», «в 7 микрорайоне», «в 10 классе», and
    «в 7» or «в 3», which may be the morning or the evening."""
    found: set[time] = set()
    for m in _HOUR_SAID.finditer(text):
        word, hour, hours_word, part = m.group(1).lower(), int(m.group(2)), m.group(3), (m.group(4) or "").lower()
        if part == "утра" and 7 <= hour <= 11:
            found.add(time(hour))
        elif part == "вечера" and 4 <= hour <= 11:
            found.add(time(hour + 12))
        elif part == "дня" and (word != "на" or hours_word) and (hour == 12 or 1 <= hour <= 6):
            found.add(time(hour % 12 + 12))  # «на 2 дня» is two days, «на 2 часа дня» is 14:00
        elif not part and word != "на" and 9 <= hour <= 23 and (hours_word or _PHRASE_ENDS.match(text, m.end())):
            found.add(time(hour))
    return found


def _named(text: str, today: date) -> tuple[set[date], set[time], bool]:
    """(the days, the times, whether the words leave the day or the time open) of a message."""
    # Here, not at the top: many modules import slots first, and confirmations brings the follow-up and channel code.
    from .confirmations import clock_times, day_months, weekdays

    text = _PHONE_RUN.sub(" ", text or "")
    unclear = bool(_NOT_EXACT.search(text))
    days: set[date] = {today + timedelta(days=shift) for pattern, shift in _EXACT_DAYS if pattern.search(text)}
    for weekday in weekdays(text):
        ahead = (weekday - today.weekday()) % 7
        if ahead == 0:
            unclear = True  # «в среду», said on a Wednesday: this one or the next
        days.add(today + timedelta(days=ahead))
    dated = set(day_months(text))
    for m in _DAY_NUMBER.finditer(text):
        if text[:m.start()].rstrip().lower().endswith("саат"):
            continue  # «саат 10го» is ten o'clock
        day = int(m.group(1))
        if m.group(2):
            month = next(i for i, start in enumerate(_MONTH_STARTS, 1) if m.group(2).lower().startswith(start))
        else:  # «12 числа»: this month's, or the next one's when it has passed
            month = today.month if day >= today.day else today.month % 12 + 1
        dated.add((day, month))
    for day, month in dated:
        try:
            named = date(today.year, month, day)
            if named < today:
                named = date(today.year + 1, month, day)  # «05.01», said in December
        except ValueError:
            unclear = True  # «31-го» in November
            continue
        if (named - today).days > 60:
            unclear = True  # a date that has passed, or one nobody books yet
        days.add(named)
    # Minutes are never moved by a word: «Добрый вечер! … на 9:00» is nine in the morning. «Саат 10го» comes with them.
    times = {time(int(x[:2]), int(x[3:])) for x in clock_times(text)}
    times |= _hours_said(_CLOCK_RUN.sub(" ", text))  # «10:15те» is a quarter past ten, not also 15:00
    return days, {t for t in times if 7 <= t.hour <= 23}, unclear


def named_time(text: str, today: date) -> datetime | None:
    """The one day and the one time a customer's message names: «на четверг в 15:00», «бейшемби күнү саат 10го»,
    «завтра в 18:00», «06.11 в 12:00», «в пятницу в 6 вечера». None when the day or the time is missing, or when the
    words leave a choice: two days, two times, «в следующий четверг», «после 15:00», a weekday that is today, a date
    that has passed.

    requested_time above reads only «сегодня», «завтра» and «послезавтра», and its answer goes into the prompt as a
    hint. This one never reaches the model: the engine checks the model's choice of a time against it
    (engine._time_the_number_missed)."""
    days, times, unclear = _named(text, today)
    if unclear or len(days) != 1 or len(times) != 1:
        return None
    return datetime.combine(next(iter(days)), next(iter(times)))


def names_a_day_or_a_time(text: str, today: date) -> bool:
    """«Давайте в 16:00», «лучше в пятницу», «на 8»: the customer is choosing, even where named_time cannot tell
    what. Wider than named_time on purpose: after such a message the earlier words no longer hold."""
    days, times, unclear = _named(text, today)
    plain = _PHONE_RUN.sub(" ", text or "")
    return bool(days or times or unclear or any(p.search(plain) for p, _ in _DAY_WORDS) or any(p.search(plain) for p in _TIMES))


def close_dates(session: Session, business: Business, days: set[date]) -> int:
    """Remove the free times on closed dates; returns how many bookings already fall on them (they stay: the owner
    moves or cancels them, the customer must hear it from a person). Altegio's schedule lives in Altegio."""
    if not days:
        return 0
    lo, hi = datetime.combine(min(days), time.min), datetime.combine(max(days) + timedelta(days=1), time.min)
    if not business.altegio_location_id:
        free = [slot for slot in session.exec(select(Slot).where(
            Slot.business_id == business.id, Slot.status == "free", Slot.taken == 0, Slot.start >= lo, Slot.start < hi)).all()
            if slot.start.date() in days]
        drop_slots(session, free)
    booked = session.exec(select(Booking).where(Booking.business_id == business.id, Booking.status == "booked",
                                                Booking.start >= lo, Booking.start < hi, not_test(Booking, business.id))).all()
    return sum(1 for b in booked if b.start.date() in days)
