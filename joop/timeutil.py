"""Time helpers.

Convention used across the project:
- columns ending in ``_at`` hold naive UTC datetimes;
- slot and booking ``start`` hold naive local time of the business (its timezone setting).
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TZ = "Asia/Bishkek"
WEEKDAYS_SHORT = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
WEEKDAYS_FULL = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


def _real_utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


clock = _real_utcnow  # tests freeze the clock here; everything that asks "what time is it" goes through utcnow()


def utcnow() -> datetime:
    return clock()


def get_tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TZ)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TZ)


def utc_to_local(dt_utc: datetime, tz_name: str | None) -> datetime:
    return dt_utc.replace(tzinfo=timezone.utc).astimezone(get_tz(tz_name)).replace(tzinfo=None)


def local_to_utc(dt_local: datetime, tz_name: str | None) -> datetime:
    return dt_local.replace(tzinfo=get_tz(tz_name)).astimezone(timezone.utc).replace(tzinfo=None)


def local_now(tz_name: str | None, now_utc: datetime | None = None) -> datetime:
    return utc_to_local(now_utc or utcnow(), tz_name)


def parse_hhmm(value: str | None, default: time | None = None) -> time | None:
    """Parse '9', '09:00', '9.30' into a time. Returns `default` when the value is unusable."""
    s = (value or "").strip().replace(".", ":")
    if not s:
        return default
    parts = s.split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 and parts[1] else 0
        return time(hour, minute)
    except (ValueError, IndexError):
        return default


def parse_days_off(value: str | None) -> set[int]:
    """'6,7' -> {6, 7}. ISO weekdays: 1 = Monday ... 7 = Sunday."""
    days: set[int] = set()
    for part in (value or "").replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit() and 1 <= int(part) <= 7:
            days.add(int(part))
    return days


CLOSED_DAYS_MAX = 60  # dates a business may close in one setting: holidays, a vacation, not a second schedule


def parse_closed_dates(value: str | None) -> set[date]:
    """Business.closed_dates: ISO dates, comma separated ('2026-12-31,2027-01-01'); anything else is skipped."""
    out: set[date] = set()
    for part in (value or "").split(","):
        try:
            out.add(date.fromisoformat(part.strip()))
        except ValueError:
            continue
    return out


def read_closed_dates(text: str, today: date) -> tuple[list[date], str]:
    """What an owner types, «31.12–02.01, 08.03» or «31.12.2026-02.01.2027»: the dates and an error ('' when fine).
    A day and month without a year is the next one not in the past; a range may cross the new year."""
    days: set[date] = set()
    for part in re.split(r"[,;\n]+", text or ""):
        part = part.strip()
        if not part:
            continue
        ends = [e.strip() for e in re.split(r"\s*[–—-]\s*(?=\d)", part)]
        if len(ends) > 2:
            return [], f"Не понял «{part}»: пишите дату (31.12) или промежуток (31.12–02.01)."
        parsed = [_day_month(e, today) for e in ends]
        if None in parsed:
            return [], f"Не понял «{part}»: пишите дату (31.12) или промежуток (31.12–02.01)."
        first, last = parsed[0], parsed[-1]
        if len(ends) == 2 and _no_year(ends[0]) and first > today:
            # «01.01–07.01» typed on 2 January means the break that has begun, not next year's: when the range,
            # started last time round, still reaches today, keep that start (past days are dropped on save)
            begun = _day_month(ends[0], today, year=first.year - 1)
            end = _day_month(ends[-1], today, year=begun.year if begun and last.replace(year=begun.year) >= begun else (begun.year + 1 if begun else 0))
            if begun is not None and end is not None and begun <= today <= end:
                first, last = begun, end
        if last < first and _no_year(ends[-1]):
            last = _day_month(ends[-1], today, year=first.year + 1)  # «31.12–02.01»: the end is next year's
        if last is None or last < first:
            return [], f"В «{part}» конец раньше начала."
        if (last - first).days >= CLOSED_DAYS_MAX:
            return [], f"Не больше {CLOSED_DAYS_MAX} дней подряд."
        day = first
        while day <= last:
            days.add(day)
            day += timedelta(days=1)
    if len(days) > CLOSED_DAYS_MAX:
        return [], f"Не больше {CLOSED_DAYS_MAX} нерабочих дней."
    return sorted(days), ""


def _no_year(text: str) -> bool:
    return len(text.split(".")) == 2


def _day_month(text: str, today: date, year: int | None = None) -> date | None:
    """«08.03» → the next 8 March not in the past (29 February: the next leap year); «08.03.2027» as written.
    `year`: resolve a date without a year in that year instead."""
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?", text)
    if not m:
        return None
    day, month, typed = int(m.group(1)), int(m.group(2)), m.group(3)
    if typed or year is not None:
        try:
            return date(int(typed) if typed else year, month, day)
        except ValueError:
            return None
    for y in range(today.year, today.year + 5):
        try:
            found = date(y, month, day)
        except ValueError:
            continue  # 29 February in a common year
        if found >= today:
            return found
    return None


def show_closed_dates(value: str | None, today: date) -> str:
    """The stored dates for the form, ranges joined: «31.12.2026–02.01.2027, 08.03.2027». Past dates are left out."""
    days = sorted(d for d in parse_closed_dates(value) if d >= today)
    runs: list[tuple[date, date]] = []
    for d in days:
        if runs and (d - runs[-1][1]).days == 1:
            runs[-1] = (runs[-1][0], d)
        else:
            runs.append((d, d))
    return ", ".join(f"{a:%d.%m.%Y}" if a == b else f"{a:%d.%m.%Y}–{b:%d.%m.%Y}" for a, b in runs)


def is_off_hours(local_dt: datetime, work_start: str, work_end: str, days_off: str, closed_dates: str = "") -> bool:
    """True when the business is closed at this local time (day off, a closed date, or outside working hours)."""
    if local_dt.isoweekday() in parse_days_off(days_off):
        return True
    if closed_dates and local_dt.date() in parse_closed_dates(closed_dates):
        return True
    start = parse_hhmm(work_start, time(9, 0))
    end = parse_hhmm(work_end, time(19, 0))
    current = local_dt.time()
    return not (start <= current < end)


def fmt_slot(dt: datetime) -> str:
    """'Вт 04.11 10:00'"""
    return f"{WEEKDAYS_SHORT[dt.weekday()]} {dt:%d.%m %H:%M}"


def fmt_dt(dt: datetime | None) -> str:
    return "" if dt is None else f"{dt:%d.%m.%Y %H:%M}"


def fmt_date_long(dt: datetime) -> str:
    """'вторник, 04.11.2026'"""
    return f"{WEEKDAYS_FULL[dt.weekday()]}, {dt:%d.%m.%Y}"
