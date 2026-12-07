"""Contradictions in what the AI is told: the same fact written twice, two ways.

Weekly review of 4 Dec 2026: Podium's AI Studio Insights flags contradictory instructions to its AI employee
(https://www.podium.com/whats-new/podium-release-26-10). Here code finds them, no model needed: the AI reads the hours
text, the working hours, the days off, the price list and the answers to frequent questions, and when two of them
disagree one customer hears one thing and the next another.

Checked (rows still from the sign-up example are skipped: customers do not see them):
- the hours text against the working hours («Пн–Пт 9:00–18:00» while the settings say 10:00–20:00);
- the hours text against the days off («вс — выходной» while Sunday is open, «без выходных» while one is closed);
- an answer naming a service at a price other than the price list's;
- one question answered twice, differently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlmodel import Session, select

from . import samples
from .models import Business, Faq, Service
from .timeutil import WEEKDAYS_SHORT, parse_days_off

_TIME = re.compile(r"(?<![\d.])([01]?\d|2[0-3])[:.]([0-5]\d)(?![\d.])")
# «1.01–7.01» or «31.12.2026–7.01.2027» are dates, not times; «9.00-18.00» (minutes 00/15/30/45) are times
_DATES = re.compile(r"\b\d{1,2}\.(?!(?:00|15|30|45)\b)\d{1,2}(?:\.\d{4})?\s*[–—-]\s*\d{1,2}\.\d{1,2}(?:\.\d{4})?\b|"
                    r"\b\d{1,2}\.\d{1,2}\.\d{4}\b")
_EVERY_DAY = re.compile(r"без выходных|ежедневно|каждый день|круглосуточно|7 дней в неделю", re.I)
_DAY_NAMES = {  # how owners write weekdays: short and full, Russian
    1: ("пн", "понедельник"), 2: ("вт", "вторник"), 3: ("ср", "среда", "среду"), 4: ("чт", "четверг"),
    5: ("пт", "пятница", "пятницу"), 6: ("сб", "суббота", "субботу"), 7: ("вс", "воскресенье"),
}
_SOM = re.compile(r"(\d[\d\s]*\d|\d)\s*(?:сом|с\b|KGS)", re.I)


@dataclass(frozen=True)
class Conflict:
    text: str  # one sentence for the owner, both versions quoted
    href: str  # where to fix it
    text_ky: str = ""  # the same in Kyrgyz, for the owner's app (check with a native speaker)


def _hhmm(h: str, m: str) -> str:
    return f"{int(h):02d}:{m}"


def _hours(b: Business) -> list[Conflict]:
    text = b.hours_text or ""
    found: list[Conflict] = []
    times = sorted({_hhmm(h, m) for h, m in _TIME.findall(_DATES.sub(" ", text))})
    if len(times) >= 2 and (times[0] != b.work_start or times[-1] != b.work_end):
        found.append(Conflict(f"В тексте часов «{text}» — с {times[0]} до {times[-1]}, а рабочее время в настройках — "
                              f"с {b.work_start} до {b.work_end}. ИИ может назвать одно время, а записать на другое.", "/panel/settings",
                              f"Саат текстинде «{text}» — {times[0]}–{times[-1]}, ал эми жөндөөлөрдөгү иш убактысы — "
                              f"{b.work_start}–{b.work_end}. ИИ бир убакытты айтып, башкасына жазышы мүмкүн."))
    off = parse_days_off(b.days_off)
    if _EVERY_DAY.search(text) and off and not re.search(r"\bкроме\b", text, re.I):  # «ежедневно, кроме вс» names the day
        days = ", ".join(WEEKDAYS_SHORT[d - 1] for d in sorted(off))
        found.append(Conflict(f"В тексте часов «{text}» — без выходных, а выходные отмечены: {days}.", "/panel/settings",
                              f"Саат текстинде «{text}» — дем алышсыз, ал эми дем алыш күндөр белгиленген: {days}."))
    named = set()
    for part in re.split(r"[,;\n]", text.lower()):
        if "выходн" not in part:
            continue
        words = set(re.findall(r"[а-яё]+", part))
        named |= {day for day, names in _DAY_NAMES.items() if words & set(names)}
    open_named = sorted(named - off)
    if open_named:
        days = ", ".join(WEEKDAYS_SHORT[d - 1] for d in open_named)
        found.append(Conflict(f"В тексте часов «{text}» {days} — выходной, а в настройках этот день рабочий.", "/panel/settings",
                              f"Саат текстинде «{text}» {days} — дем алыш, ал эми жөндөөлөрдө бул күн жумуш күнү."))
    return found


def _prices(services: list[Service], faq: list[Faq]) -> list[Conflict]:
    found: list[Conflict] = []
    priced = [x for x in services if x.price_value and len(x.name) >= 4]
    for entry in faq:
        for sentence in re.split(r"(?<=[.!?\n])\s*", entry.answer):
            low = sentence.lower()
            named = [x for x in priced if x.name.lower() in low]
            if len(named) != 1:  # two services in one sentence: which sum is whose is not for code to guess
                continue
            service = named[0]
            sums = {int(re.sub(r"\s", "", m)) for m in _SOM.findall(sentence)}
            if sums and service.price_value not in sums:
                said = ", ".join(f"{n:,}".replace(",", " ") for n in sorted(sums))
                found.append(Conflict(f"В ответе на «{entry.question}» {service.name} — {said} сом, а в прайсе — "
                                      f"{service.price}.", "/panel/faq",
                                      f"«{entry.question}» деген суроого жоопто {service.name} — {said} сом, ал эми "
                                      f"прайста — {service.price}."))
    return found


def _norm(question: str) -> str:
    return " ".join(re.findall(r"[a-zа-яёөүң0-9]+", question.lower()))


def _twice(faq: list[Faq]) -> list[Conflict]:
    seen: dict[str, Faq] = {}
    found: list[Conflict] = []
    for entry in faq:
        key = _norm(entry.question)
        first = seen.setdefault(key, entry)
        if first is not entry and _norm(first.answer) != _norm(entry.answer):
            found.append(Conflict(f"На вопрос «{entry.question}» записаны два разных ответа. Оставьте один.", "/panel/faq",
                                  f"«{entry.question}» деген суроого эки башка жооп жазылган. Бирөөнү калтырыңыз."))
    return found


def find(session: Session, business: Business) -> list[Conflict]:
    hidden = samples.hidden_from_customers(session, business, "")
    services = [x for x in session.exec(select(Service).where(Service.business_id == business.id)).all()
                if x.id not in hidden.services]
    faq = [x for x in session.exec(select(Faq).where(Faq.business_id == business.id).order_by(Faq.id)).all()
           if x.id not in hidden.faq]
    return (([] if hidden.hours else _hours(business)) + _prices(services, faq) + _twice(faq))
