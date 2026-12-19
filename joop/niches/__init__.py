"""Niche packs: what differs between a dental clinic, a restaurant or a real-estate agency.

Each pack is a folder with pack.yaml (labels, enabled outcomes, rules), demo.yaml (a fictional demo
business) and cases.yaml (evaluation dialogues). The core reads packs; it never checks niche names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

PACKS_DIR = Path(__file__).parent
OUTCOMES = {"booking", "request", "order", "lead", "handoff", "stay"}  # stay: dates of a room or hall, joop/stays.py
# A hotel books nights (check-in to check-out), a banquet hall books one date, car rental books days from pickup to return.
STAY_BY = {"night", "day", "rental"}
STAY_WORDS = {"", "yurt"}  # what a night-based stay books when it is not a hotel room
ROUTE_WORDS = {"", "passengers"}  # what a priced route carries: goods (cargo) or passengers (a taxi)
# Optional modules a pack switches on: level_test (joop/placement.py), group_classes (slots with several
# seats), memberships (passes and packages of visits, joop/memberships.py), jobs (order status for items
# left for work, joop/jobs.py), area_price (estimates for prices per m², joop/area_price.py),
# repeat_order (the last order ready to repeat, joop/repeat_order.py), route_price (prices by route, joop/routes.py),
# prescription (prescription medicines are not delivered, joop/prescription.py), deals (a board of stages for sales that
# take weeks and a manager — a flat, a wholesale batch, a banquet — moved by people, joop/deals.py; the AI never sees it).
# The settings field the AI reads as how a customer is served (Business.booking_policy), named by what the customers
# of this business come for (Pack.promise); joop/web/app.POLICY_LABEL is the same with an example.
POLICY_WORDS = {"booking": "порядок записи", "order": "порядок заказа", "stay": "порядок брони",
                "request": "порядок работы с заявкой"}
# What a business's customers end up with, in the cases the panel's sentences need: «записи» where a person's time is
# booked, «заказы», «брони» (a stay, or a place that seats guests), and «заявки» where the request is the whole job.
RESULT_CASES = {"booking": ("записи", "записей", "записях", "записями"), "order": ("заказы", "заказов", "заказах", "заказами"),
                "stay": ("брони", "броней", "бронях", "бронями"), "request": ("заявки", "заявок", "заявках", "заявками")}
CASES = ("nom", "gen", "prep", "ins")


def joined(words: list[str]) -> str:
    """«a», «a и b», «a, b и c»."""
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " и " + words[-1]


FEATURES = {"level_test", "group_classes", "memberships", "jobs", "area_price", "repeat_order", "route_price", "prescription",
            "deals"}


@dataclass(frozen=True)
class Pack:
    name: str
    label: str  # shown in the panel: "Стоматологии"
    who: str  # genitive for the prompt: "стоматологической клиники"
    catalog_label: str = "Прайс"
    catalog_item: str = "услуга"
    resource_label: str = "Специалисты"
    resource_item: str = "специалист"
    outcomes: frozenset[str] = frozenset({"booking", "request", "handoff"})
    party_size: bool = False  # bookings carry a number of guests checked against resource capacity
    lead_fields: tuple[str, ...] = ()  # what to ask before a qualified lead
    lead_label: str = ""  # how staff see such a lead: «Заявка на перевозку», «Заявка на обучение»
    order_modes: tuple[str, ...] = ("pickup", "delivery")
    rules: tuple[str, ...] = field(default_factory=tuple)
    features: frozenset[str] = frozenset()
    stay_by: str = "night"
    stay_words: str = ""  # "yurt": the nights are booked in yurts, and every screen and instruction says so
    route_words: str = ""  # "passengers": the route hints of `route_price` speak of a ride, not of goods
    jobs_delivered: bool = False  # jobs are made to order and delivered (furniture), not picked up (repair)
    lead_minutes: int = 60  # free times offered no sooner than this; a car wash takes «можно сейчас?» in 15 minutes
    hidden: bool = False  # a variant of «Другой бизнес» chosen by the sign-up questions, not from the list of niches
    comes_to_client: bool = False  # the work happens at the customer's place (cleaning, water, cargo): no counter for a QR sign
    hold_days: int = 0  # pickup orders not collected by the end of «placed + hold_days» are released (joop/holds.py)
    job_overrides: tuple[tuple[str, str], ...] = ()  # pack.yaml «job_words»: the «Заказы в работе» page's own words
    resources_are_people: bool = True  # False: customers book tables, boxes, posts or rooms, not a person

    def has(self, outcome: str) -> bool:
        return outcome in self.outcomes

    def offers(self, feature: str) -> bool:
        return feature in self.features

    @property
    def ties_logins(self) -> bool:
        """A staff login can be tied to one of the business's people only where customers book a person for a time
        (a master, a doctor): such a login sees that person's bookings. A yurt, a car, a table, a car-wash box or an
        event host has no bookings of a person to see, and a login tied to one would be shut out of everything else.
        The panel, the owner's app and the checks on every request (joop/web/app.py) go by this one rule, so a login
        tied before the rule changed is an ordinary staff login."""
        return self.has("booking") and not self.has("stay") and self.resources_are_people

    @property
    def job_words(self) -> dict[str, str]:
        """Words of the «Заказы в работе» page: repair (picked up), furniture (delivered), or the pack's own."""
        words = dict(JOB_WORDS["delivered" if self.jobs_delivered else "repair"])
        words.update(dict(self.job_overrides))
        return words

    @property
    def serves_tables(self) -> bool:
        """A cafe or restaurant: orders and bookings at tables, a QR code on every table."""
        return self.has("order") and self.has("booking") and self.party_size

    @property
    def books_places(self) -> bool:
        """Bookings are of a place that seats guests (a café table, a karaoke room, a bowling lane), not of a person's
        time: customers reserve it («бронь»), nobody «записывается» to a café (the customer's pages: joop/web/menu.py,
        joop/web/booking_page.py). A room for nights is a stay, not this."""
        return self.has("booking") and self.party_size

    @property
    def orders_first(self) -> bool:
        """A shop (florist, wholesale, Instagram shop): orders are its results, not bookings or stays."""
        return self.has("order") and not self.has("booking") and not self.has("stay")

    @property
    def promise(self) -> str:
        """What this business's customers come for, first of: order, booking, stay, request (what printed QR codes
        promise, joop/web/app.PROMISE, and what the settings call its rules)."""
        return "order" if self.has("order") else "booking" if self.has("booking") else "stay" if self.has("stay") else "request"

    def results(self, case: str = "nom", leads: bool = False) -> list[str]:
        """What customers end up with here, in a case (CASES): «записи»; a café's «заказы», «брони»; a hotel's «брони».
        `leads`: and the requests staff call back, which every business has («записи», «заявки»)."""
        i = CASES.index(case)
        visit = "stay" if self.books_places else "booking"  # a table or a room is reserved, a person's time is booked
        kinds = (["order", visit] if self.has("order") and self.has("booking")  # a café: dishes ordered, tables reserved
                 else [visit] if self.has("booking") else [self.promise])
        words = [RESULT_CASES[kind][i] for kind in kinds]
        if leads and "request" not in kinds:
            words.append(RESULT_CASES["request"][i])
        return words

    @property
    def policy_word(self) -> str:
        return POLICY_WORDS[self.promise]

    @property
    def online_label(self) -> str:
        """The panel's name for the public price page (joop/web/menu.py)."""
        return "QR-меню" if self.serves_tables else "Каталог онлайн" if self.has("order") else "Прайс онлайн"

    @property
    def stay_kind(self) -> str:
        """What a stay books, for the words on screens, in the app and in the AI's instructions: a hall for a date,
        a car, a yurt or a hotel room for nights."""
        return "hall" if self.by_day else "car" if self.rental else self.stay_words or "room"

    @property
    def stay_noun(self) -> str:
        """What is booked, in «Брони …» and «броней … сделал ИИ»."""
        return {"hall": "залов", "car": "машин", "yurt": "юрт"}.get(self.stay_kind, "номеров")

    @property
    def rental(self) -> bool:
        """Stays are rentals of a vehicle (car hire): days from pickup to return, no guests."""
        return self.stay_by == "rental"

    @property
    def by_day(self) -> bool:
        """Stays are single dates (a banquet hall, an event venue), not nights from check-in to check-out."""
        return self.stay_by == "day"

    def examples(self) -> tuple[str, str]:
        """A Russian and a Kyrgyz first message of this niche's customers, for the test chat's hint."""
        return _examples(self.name)

    @property
    def dir(self) -> Path:
        return PACKS_DIR / self.name

    @property
    def demo_file(self) -> Path:
        return self.dir / "demo.yaml"

    @property
    def cases_file(self) -> Path:
        return self.dir / "cases.yaml"


JOB_WORDS = {
    "repair": {
        "intro": "Принимаете вещь, телефон или машину — запишите здесь.",
        "item_label": "Что сдали и что сделать", "item_placeholder": "Пальто, химчистка",
        "price_placeholder": "600 сом", "note_placeholder": "например: ждём запчасть",
    },
    "delivered": {
        "intro": "Изготавливаете на заказ — запишите заказ здесь.",
        "item_label": "Что изготавливаем", "item_placeholder": "Кухня 3,2 м, фасады МДФ",
        "price_placeholder": "150 000 сом", "note_placeholder": "например: ждём фасады",
    },
}


def _load(name: str) -> Pack:
    data = yaml.safe_load((PACKS_DIR / name / "pack.yaml").read_text(encoding="utf-8")) or {}
    outcomes = frozenset(data.get("outcomes") or ["booking", "request", "handoff"])
    unknown = outcomes - OUTCOMES
    if unknown:
        raise ValueError(f"Pack {name}: unknown outcomes {sorted(unknown)}")
    features = frozenset(data.get("features") or [])
    if features - FEATURES:
        raise ValueError(f"Pack {name}: unknown features {sorted(features - FEATURES)}")
    stay_by = data.get("stay_by") or "night"
    if stay_by not in STAY_BY:
        raise ValueError(f"Pack {name}: stay_by must be one of {sorted(STAY_BY)}")
    route_words = str(data.get("route_words") or "")
    if route_words not in ROUTE_WORDS:
        raise ValueError(f"Pack {name}: route_words must be one of {sorted(ROUTE_WORDS)}")
    stay_words = str(data.get("stay_words") or "")
    if stay_words not in STAY_WORDS or (stay_words and stay_by != "night"):
        raise ValueError(f"Pack {name}: stay_words must be one of {sorted(STAY_WORDS)}, for stays by the night")
    return Pack(
        name=name,
        label=data["label"],
        who=data["who"],
        catalog_label=data.get("catalog_label", "Прайс"),
        catalog_item=data.get("catalog_item", "услуга"),
        resource_label=data.get("resource_label", "Специалисты"),
        resource_item=data.get("resource_item", "специалист"),
        outcomes=outcomes,
        party_size=bool(data.get("party_size", False)),
        lead_fields=tuple(data.get("lead_fields") or ()),
        lead_label=str(data.get("lead_label") or ""),
        order_modes=tuple(data.get("order_modes") or ("pickup", "delivery")),
        rules=tuple(data.get("rules") or ()),
        features=features,
        stay_by=stay_by,
        stay_words=stay_words,
        route_words=route_words,
        jobs_delivered=bool(data.get("jobs_delivered", False)),
        lead_minutes=max(0, int(data.get("lead_minutes", 60))),
        hold_days=max(0, int(data.get("hold_days", 0))),
        hidden=bool(data.get("hidden", False)),
        comes_to_client=bool(data.get("comes_to_client", False)),
        job_overrides=_job_words(name, data.get("job_words") or {}),
        resources_are_people=bool(data.get("resources_are_people", True)),
    )


def _job_words(name: str, words: dict) -> tuple[tuple[str, str], ...]:
    unknown = set(words) - set(JOB_WORDS["repair"])
    if unknown:
        raise ValueError(f"Pack {name}: unknown job_words {sorted(unknown)}")
    return tuple((k, str(v)) for k, v in words.items())


DEFAULT_EXAMPLES = ("Сколько стоит консультация?", "Эртең жазылсам болобу?")


@lru_cache
def _examples(name: str) -> tuple[str, str]:
    """The first Russian and the first Kyrgyz turn of the pack's evaluation dialogues (cases.yaml)."""
    path = PACKS_DIR / name / "cases.yaml"
    cases = (yaml.safe_load(path.read_text(encoding="utf-8")) or []) if path.exists() else []
    ru = next((c["turns"][0] for c in cases if c.get("expect_lang") != "ky" and c.get("turns")), DEFAULT_EXAMPLES[0])
    ky = next((c["turns"][0] for c in cases if c.get("expect_lang") == "ky" and c.get("turns")), DEFAULT_EXAMPLES[1])
    return ru, ky


@lru_cache
def all_packs() -> dict[str, Pack]:
    names = sorted(p.parent.name for p in PACKS_DIR.glob("*/pack.yaml"))
    return {n: _load(n) for n in names}


def picker_packs(keep: str = "") -> dict[str, Pack]:
    """The packs as people choose them: by Russian name, «Другой бизнес» last (all_packs() is by English key).
    The variants of «Другой бизнес» are not listed; `keep` names one that is, for the business that has it."""
    packs = {k: p for k, p in all_packs().items() if not p.hidden or k == keep}
    return dict(sorted(packs.items(), key=lambda kv: (kv[1].label == packs["other"].label, kv[1].label.casefold())))


def other_kind(by_time: bool, goods: bool, delivery: bool) -> str:
    """«Другой бизнес» by three answers: do you book customers for a time, do you sell goods, do you deliver."""
    if goods and by_time:
        return "other_mixed_delivery" if delivery else "other_mixed"
    if goods:
        return "other_delivery" if delivery else "other_goods"
    return "other" if by_time else "other_requests"


def get_pack(name: str | None) -> Pack:
    packs = all_packs()
    return packs.get(name or "", packs["other"])
