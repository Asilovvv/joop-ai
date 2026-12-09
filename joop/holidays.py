"""Public holidays of Kyrgyzstan, and the hint «close them» two weeks before a break.

Dates come from the Labour Code (article 66) and the ministry's production calendar for the year; an owner who works
on a holiday just ignores the hint. Only breaks whose dates are fixed are listed: Orozo ait and Kurman ait follow the
lunar calendar and are announced by the cabinet each year, so they are not guessed here.

2027: order №313 of the Ministry of Labour of 1 Dec 2026, as reported by economist.kg on 3 Dec 2026
(https://economist.kg/exclusive/2026/12/03/proizvodstvennyy-kalendar-kyrgyzstan-2027/): 1–7 January (New Year
holidays and Christmas), 27 January (presidential election), 6–8 March, 1–9 May, 31 August.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .timeutil import parse_closed_dates, parse_days_off

HINT_DAYS = 14  # how early the hint shows


@dataclass(frozen=True)
class Break:
    name: str
    name_ky: str
    first: date
    last: date

    @property
    def days(self) -> list[date]:
        return [self.first + timedelta(days=i) for i in range((self.last - self.first).days + 1)]

    @property
    def typed(self) -> str:
        """As the owner would type it in «Нерабочие дни»: «01.01–07.01»."""
        return f"{self.first:%d.%m}" if self.first == self.last else f"{self.first:%d.%m}–{self.last:%d.%m}"


BREAKS: dict[int, list[Break]] = {
    2026: [
        Break("Новый год", "Жаңы жыл", date(2026, 12, 31), date(2026, 12, 31)),  # the owner's choice, not a holiday
    ],
    2027: [
        Break("Новогодние каникулы и Рождество", "Жаңы жылдык каникул жана Рождество", date(2027, 1, 1), date(2027, 1, 7)),
        Break("День выборов президента", "Президенттик шайлоо күнү", date(2027, 1, 27), date(2027, 1, 27)),
        Break("8 Марта", "8-Март", date(2027, 3, 6), date(2027, 3, 8)),
        Break("Майские праздники", "Май майрамдары", date(2027, 5, 1), date(2027, 5, 9)),
        Break("День независимости", "Эгемендүүлүк күнү", date(2027, 8, 31), date(2027, 8, 31)),
    ],
}


def upcoming(today: date, closed_dates: str, days_off: str) -> Break | None:
    """The next break starting within HINT_DAYS whose working days the business has not closed yet; None otherwise.
    31 December is offered with the New Year holidays as one range."""
    closed = parse_closed_dates(closed_dates)
    off = parse_days_off(days_off)
    for year in (today.year, today.year + 1):
        for b in BREAKS.get(year, []):
            if b.first < today or b.first > today + timedelta(days=HINT_DAYS):
                continue
            if b.name == "Новый год":  # offered together with 1–7 January, when that year is known
                nxt = next((x for x in BREAKS.get(year + 1, []) if x.first == date(year + 1, 1, 1)), None)
                if nxt is not None:
                    b = Break(nxt.name, nxt.name_ky, b.first, nxt.last)
            if any(d not in closed and d.isoweekday() not in off for d in b.days):
                return b
    return None


def close_effect(niche: str) -> str:
    """What closing the days does, by what the business's customers do there: no times offered where they book a
    time, no rooms (cars, halls) booked where they book dates (joop/stays.py checks), else only what the AI says."""
    from .niches import get_pack

    pack = get_pack(niche)
    if pack.has("booking"):
        return "ИИ не предложит на них запись"
    if pack.has("stay"):
        return "ИИ не забронирует эти даты"
    return "ИИ скажет клиентам, что вы не работаете"


def digest_text(business, today: date, base_url: str) -> str | None:
    """The morning digest's one line about the coming break, sent once per break: the first morning the hint shows.
    The caller marks the business with mark_hinted once the digest is delivered."""
    from . import samples

    if not business.closed_dates and samples.hours_are_example(business):
        return None
    found = upcoming(today, business.closed_dates, business.days_off)
    if found is None or business.holiday_hinted == found.last.isoformat():
        return None  # keyed on the break's last day: 31.12–07.01 announced in December is not announced again on 1 January
    return (f"Скоро {found.name}: {found.typed}. Если вы не работаете в эти дни, закройте их, и {close_effect(business.niche)}: "
            f"{base_url}/panel → «Закрыть эти дни», или в приложении на экране «Сегодня».")


def mark_hinted(business, today: date) -> None:
    """After the digest with digest_text's line went out: not again for this break."""
    found = upcoming(today, business.closed_dates, business.days_off)
    if found is not None:
        business.holiday_hinted = found.last.isoformat()
