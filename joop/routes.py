"""Prices by route (cargo and moving, taxi transfers): the code finds the route in the price list, the model only repeats it.

A pack switches it on with ``features: [route_price]``. A price list line names its route as «Бишкек — Ош, ...».
When the customer's recent messages name two places, the prompt gets the matching lines (either direction), so
«из Джалал-Абада в Бишкек» finds «Бишкек — Джалал-Абад» whatever the spelling. A route that is not in the
price list is said to be missing, so the model asks the manager instead of guessing a price from the distance.
"""

from __future__ import annotations

import re

from sqlmodel import Session, select

from .models import Conversation, Message, Service

LOOK_BACK = 6
# One place = its spellings (Russian, Kyrgyz, Latin, short forms). Word stems: «Оша», «Ошке», «в Нарын».
PLACES: dict[str, tuple[str, ...]] = {
    "Бишкек": ("бишкек", "bishkek", "фрунзе"),
    "Ош": ("ош", "osh"),
    "Джалал-Абад": ("джалал-абад", "жалал-абад", "джалалабад", "жалалабад", "jalal-abad"),
    "Каракол": ("каракол", "karakol"),
    "Нарын": ("нарын", "naryn"),
    "Талас": ("талас", "talas"),
    "Баткен": ("баткен", "batken"),
    "Токмок": ("токмок", "токмак", "tokmok"),
    "Кара-Балта": ("кара-балта", "карабалта", "kara-balta"),
    "Чолпон-Ата": ("чолпон-ата", "чолпоната", "cholpon-ata"),
    "Балыкчы": ("балыкчы", "рыбачье", "balykchy"),
    "Кант": ("кант", "kant"),
    "Узген": ("узген", "өзгөн", "uzgen"),
    "Алматы": ("алматы", "алма-ат", "almaty"),
    "Ташкент": ("ташкент", "tashkent"),
    # the airport by its own word: «Манас» alone is also a man's name and the epic
    "Аэропорт Манас": ("аэропорт манас", "манас аэропорт", "аэропорт", "airport"),
}
AIRPORT = "Аэропорт Манас"
# A stem must start a word and may take a case ending: «Оша», «Ошко», «Бишкекке», «Нарынга», «Оштон», «Алма-Аты».
FROM_ENDINGS = ("тан", "тен", "тон", "төн", "дан", "ден", "дон", "дөн", "нан", "нен", "нон", "нөн")  # Kyrgyz «from»
TO_ENDINGS = ("ка", "ке", "ко", "кө", "га", "ге", "го", "гө", "а", "е", "о", "ө")  # Kyrgyz «to» (а/е after a vowel-final stem)
_ENDINGS = "(?:" + "|".join(sorted(set(FROM_ENDINGS + TO_ENDINGS + ("у", "ы", "ом", "ки", "ку", "та", "те", "ту", "ты")),
                                  key=len, reverse=True)) + ")?"
# «Ош базар», «Бишкек Парк»: a place inside a city, not the city.
_INSIDE = re.compile(r"\s+(?:базар\w*|рын(?:ок|ка|ке|ку)\b|парк\w*|молл\w*)", re.IGNORECASE)
# «аэропорт Алматы», «Ош аэропорту», «ташкентского аэропорта»: an airport word next to another city, or after a city's
# adjective, is that city's airport; only Bishkek's airport is Manas.
_CITY_GAP = re.compile(r"\s+(?:г\.\s*|г\s+|города\s+)?", re.IGNORECASE)
_ADJECTIVE = re.compile(r"(?<!бишкек)(?<!манас)ск(?:ий|ого|ому|ом|ой)\s+$", re.IGNORECASE)
_FROM_WORD = re.compile(r"(?:^|\s)(?:из|с|со|от)\s+$", re.IGNORECASE)
_TO_WORD = re.compile(r"(?:^|\s)(?:в|во|до|на)\s+$", re.IGNORECASE)


def _pattern(spellings: tuple[str, ...]) -> re.Pattern:
    stems = "|".join(re.escape(s) for s in sorted(spellings, key=len, reverse=True))
    return re.compile(rf"(?<![\wё])(?:{stems}){_ENDINGS}(?![\wё])", re.IGNORECASE)


_PATTERNS = {place: _pattern(spellings) for place, spellings in PLACES.items()}


def _another_airport(text: str, m: re.Match) -> bool:
    """The airport word at `m` names another city's airport: it is not Manas, and that city stands for itself."""
    if "манас" in m.group(0).lower():  # named: «аэропорт Манас», «Манас аэропорту»
        return False
    before, after = text[:m.start()], text[m.end():]
    if _ADJECTIVE.search(before):
        return True
    gap = _CITY_GAP.match(after)
    # «Аэропорттон Караколго», «Караколдон аэропортко»: a word with a Kyrgyz «from»/«to» ending is a stop of its own,
    # so a city next to it is the other end of the trip, not the airport's city.
    airport_moves = _directed(m.group(0), PLACES[AIRPORT])
    for place, pattern in _PATTERNS.items():
        if place in (AIRPORT, "Бишкек"):
            continue
        if gap and not airport_moves:
            c = pattern.match(after, gap.end())
            if c and not _directed(c.group(0), PLACES[place]):
                return True
        if any(not before[c.end():].strip() and not _directed(c.group(0), PLACES[place]) for c in pattern.finditer(before)):
            return True
    return False


def _directed(word: str, spellings: tuple[str, ...]) -> bool:
    """The word is a stem with a Kyrgyz «from» or «to» ending («Оштон», «Караколго», «аэропортко»); Russian genitive
    «Оша», «аэропорта» is not."""
    word = word.lower()
    return word not in spellings and word.endswith(FROM_ENDINGS + TO_ENDINGS[:8])


def _other_airports(text: str) -> bool:
    """The text names an airport that is not Manas («ташкентского аэропорта», «аэропорт Алматы»)."""
    return any(_another_airport(text or "", m) for m in _PATTERNS[AIRPORT].finditer(text or ""))


def _mentions(text: str) -> list[tuple[int, str, str]]:
    """(position, place, "from" | "to" | "") for each city named in the text, in order; places inside a city skipped."""
    text = text or ""
    found = []
    for place, pattern in _PATTERNS.items():
        for m in pattern.finditer(text):
            if _INSIDE.match(text, m.end()):
                continue
            if place == AIRPORT and _another_airport(text, m):
                continue
            word, before = m.group(0).lower(), text[:m.start()]
            if _FROM_WORD.search(before):  # Russian: «из Оша», «с Каракола»
                role = "from"
            elif _TO_WORD.search(before):  # «в Ош», «до Нарына»; «в Бишкеке» is where the customer is, not where to
                role = "" if re.search(r"(?:в|во)\s+$", before, re.IGNORECASE) and word.endswith(("е", "у")) else "to"
            elif word.endswith(FROM_ENDINGS):  # Kyrgyz: «Оштон», «Бишкектен»
                role = "from"
            elif word.endswith(TO_ENDINGS[:8]):  # Kyrgyz: «Бишкекке», «Нарынга»
                role = "to"
            else:
                role = ""
            found.append((m.start(), place, role))
            break
    return sorted(found)


def places_in(text: str) -> list[str]:
    """Cities named in the text, in the order they appear."""
    return [place for _, place, _ in _mentions(text)]


def route_in(text: str) -> tuple[str, str] | None | bool:
    """The route the message asks about: (from, to) in the customer's order; None when it names fewer than two cities;
    False when it names more and does not say which is «from» and which is «to»."""
    found = _mentions(text)
    if len(found) < 2:
        return None
    if len(found) == 2:
        return found[0][1], found[1][1]
    start = [p for _, p, r in found if r == "from"]
    end = [p for _, p, r in found if r == "to"]
    if len(start) == 1 and len(end) == 1 and start != end:
        return start[0], end[0]
    return False


def route_of(name: str) -> frozenset[str] | None:
    """The two cities of a price list line named «A — B ...» (any dash, with or without spaces), else None."""
    head = re.split(r"[,(]", name or "", maxsplit=1)[0]
    places = places_in(head)
    if len(places) == 2 and re.search(r"[—–-]", head):
        return frozenset(places)
    return None


# What is carried, and who confirms the price, in the hints below: goods (cargo, as before) or passengers (a taxi).
# A pack picks them with `route_words` (joop/niches/__init__.py).
CARGO_WORDS = {"where": "откуда и куда везти", "who": "менеджер",
               "fits": "если груз не подходит под строку прайса"}
PASSENGER_WORDS = {"where": "откуда и куда ехать", "who": "диспетчер",
                   "fits": "если поездка не подходит под строку прайса (другой адрес, больше пассажиров или багажа)"}
WORDS = {"": CARGO_WORDS, "passengers": PASSENGER_WORDS}


def prompt_hint(session: Session, conv: Conversation, services: list[Service], text: str,
                words: dict[str, str] = CARGO_WORDS) -> str:
    routed = [(s, route_of(s.name)) for s in services]
    routed = [(s, r) for s, r in routed if r]
    if not routed:
        return ""
    texts = [text]
    if conv.id is not None:
        texts += list(session.exec(select(Message.text).where(Message.conversation_id == conv.id, Message.role == "customer")
                                   .order_by(Message.id.desc()).limit(LOOK_BACK)).all())
    named: tuple[str, str] | None = None
    for t in texts:  # newest first: the latest message that names two cities decides
        found = route_in(t)
        if found is False:
            return (f"\nКлиент назвал больше двух городов (проверено системой). Уточни, {words['where']}; "
                    "цену пока не называй.")
        if found:
            named = found
            break
    if not named:
        return ""
    # An older route speaks for this message only when this message names no place outside it: after «из Бишкека в
    # Каракол», «а в Ош?» or «а из ташкентского аэропорта?» is a new trip, and the old route's price would be wrong.
    if named != route_in(text):
        here = set(places_in(text))
        if _other_airports(text) or not here <= set(named):
            return (f"\nМаршрут в последнем сообщении не ясен (проверено системой). Уточни, {words['where']}; "
                    "цену пока не называй и прошлую цену не повторяй.")
    want = frozenset(named)
    matches = [s for s, r in routed if r == want]
    route = f"{named[0]} — {named[1]}"
    if not matches:
        return (f"\nМаршрута {route} нет в прайсе (проверено системой). Цену не называй и по расстоянию не считай: "
                f"собери данные для заявки, {words['who']} рассчитает.")
    lines = ["", f"Маршрут {route} найден в прайсе (проверено системой):"]
    lines += [f"- {s.name}: {s.price}" + (f" ({s.note})" if s.note else "") for s in matches]
    lines.append(f"Называй только эти цены; {words['fits']}, окончательную цену подтверждает {words['who']}.")
    return "\n".join(lines)
