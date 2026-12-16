"""The sales funnel for requests: new → contacted → booked → visited, or lost — moved by the AI, not by hand.

amoCRM and Bitrix24 sell "воронки продаж": a board where a manager drags each lead through stages. In a salon
nobody drags anything, so Joop moves the stages itself from what it already knows: a staff reply in the chat
means «связались»; the business's result in the same conversation after the request means the third stage, and that
result coming true the fourth. What the result is, and the stages' words, follow what the business does (`words`):

- a visit (a clinic, a salon): a booking — «записан»; its time passed without a cancellation — «пришёл»;
- an order (a shop, a print shop): an order — «заказал»; marked «Выполнен» on the «Заказы» page — «заказ выполнен»;
- a stay (a hotel, a yurt camp, a car or a hall for a date): a stay — «забронировал»; its first day came —
  «заселился» (the car taken, the event held);
- a café (orders and table reservations): either, and either coming true;
- a request that is the whole job (a taxi, an event agency): nothing in the database shows the deal or the job
  done, so these two stages are a person's to mark, and the page says so.

Only «потерян» is always a person's call (one button). The funnel page shows the last 30 days by stage with the two
conversions that matter. `Lead.stage` keeps the same five values in every sphere; `Lead.status` (new / done) stays
what it was — "someone handled it".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlmodel import Session, select

from .models import Booking, Business, Lead, Order, Stay
from .niches import Pack, get_pack
from .stats import not_test
from .timeutil import utc_to_local

STAGES = ("new", "contacted", "booked", "visited", "lost")
LABELS = {"new": "Новая", "contacted": "Связались", "booked": "Записан", "visited": "Пришёл", "lost": "Потерян"}


@dataclass(frozen=True)
class Words:
    """What the funnel page calls the two stages that differ by sphere, its two conversions and its own rules."""

    booked: str
    visited: str
    booked_share: str  # under the share of requests that reached «booked»
    visited_share: str  # under the share of those that reached «visited»
    how: str  # what moves a request on: the page's first lines
    request: str  # the chip of a request (Lead.kind «request»)
    auto: bool = True  # the AI moves «booked» and «visited» itself

    def labels(self) -> dict[str, str]:
        return {**LABELS, "booked": self.booked, "visited": self.visited}


def words(pack: Pack) -> Words:
    if pack.has("order") and pack.has("booking"):  # a café: dishes ordered, tables reserved; or orders and visits
        if pack.books_places:
            return Words("Заказ или бронь", "Выполнено", "заявок стали заказом или бронью", "заказов и броней выполнено",
                         "появился заказ или бронь — «заказ или бронь», заказ выполнен или время брони прошло без отмены — "
                         "«выполнено»", "заявка")
        return Words("Заказ или запись", "Выполнено", "заявок стали заказом или записью", "заказов и записей выполнено",
                     "появился заказ или запись — «заказ или запись», заказ выполнен или время визита прошло без отмены — "
                     "«выполнено»", "заявка")
    if pack.has("order"):
        return Words("Заказал", "Заказ выполнен", "заявок стали заказом", "заказов выполнено",
                     "появился заказ — «заказал», заказ отмечен «Выполнен» в «Заказах» — «заказ выполнен»", "заявка")
    if pack.has("booking") and pack.books_places:  # karaoke, bowling: a room or a lane is reserved
        return Words("Забронировал", "Пришёл", "заявок стали бронью", "броней дошли до визита",
                     "появилась бронь — «забронировал», время брони прошло без отмены — «пришёл»", "бронь")
    if pack.has("booking"):
        return Words("Записан", "Пришёл", "заявок стали записью", "записей дошли до визита",
                     "появилась запись — «записан», время визита прошло без отмены — «пришёл»", "запись")
    if pack.has("stay"):
        came, day = {"car": ("Забрал машину", "выдачи машины"),
                     "hall": ("Мероприятие прошло", "мероприятия")}.get(pack.stay_kind, ("Заселился", "заезда"))
        when = f"прошёл день {day}" if pack.by_day else f"наступил день {day}"  # an event is over the day after
        return Words("Забронировал", came, "заявок стали бронью", f"броней дошли до {day}",
                     f"появилась бронь — «забронировал», {when} без отмены — «{came.lower()}»", "заявка")
    return Words("Договорились", "Выполнено", "заявок — договорились", "договорённостей выполнено",
                 "«договорились» и «выполнено» отметьте сами: у такой заявки нет записи, заказа или брони, по которым "
                 "ИИ это увидит", "заявка", auto=False)
KINDS = ("request", "lead", "handoff")  # what a funnel is about; media and error leads are not sales
WINDOW = timedelta(days=30)


def advance(session: Session, business: Business, now_utc: datetime) -> int:
    """Move stages from the facts in the database. Returns how many leads moved."""
    now_local = utc_to_local(now_utc, business.timezone)
    moved = 0
    leads = session.exec(select(Lead).where(Lead.business_id == business.id, Lead.kind.in_(KINDS), Lead.stage.in_(["new", "contacted", "booked"]),
                                           Lead.conversation_id != None, Lead.created_at >= now_utc - WINDOW)).all()  # noqa: E711
    stays = get_pack(business.niche).has("stay")
    hall = get_pack(business.niche).by_day  # «Мероприятие прошло» only when its day is over, not on its morning
    for lead in leads:
        booking = session.exec(select(Booking).where(Booking.business_id == business.id, Booking.conversation_id == lead.conversation_id,
                                                     Booking.created_at >= lead.created_at,
                                                     Booking.status == "booked").order_by(Booking.start)).first()
        orders = session.exec(select(Order).where(Order.business_id == business.id, Order.conversation_id == lead.conversation_id,
                                                  Order.created_at >= lead.created_at, Order.status != "cancelled")
                              .order_by(Order.id)).all()
        order = next((o for o in orders if o.status == "done"), orders[0] if orders else None)  # a done one first
        stay = None if booking or order or not stays else session.exec(select(Stay).where(
            Stay.business_id == business.id, Stay.conversation_id == lead.conversation_id, Stay.created_at >= lead.created_at,
            Stay.status == "booked").order_by(Stay.check_in)).first()
        if lead.stage in ("new", "contacted") and (booking or order or stay):
            lead.stage = "booked"
            session.add(lead)
            moved += 1
        came = ((booking is not None and booking.start < now_local) or (order is not None and order.status == "done")
                or (stay is not None and (stay.check_out if hall else stay.check_in) <= now_local.date()))
        if lead.stage == "booked" and came:
            lead.stage = "visited"
            session.add(lead)
            moved += 1
    return moved


def contacted(session: Session, conversation_id: int) -> None:
    """A person answered in this chat: every new request there is «связались»."""
    for lead in session.exec(select(Lead).where(Lead.conversation_id == conversation_id, Lead.stage == "new", Lead.kind.in_(KINDS))).all():
        lead.stage = "contacted"
        session.add(lead)


@dataclass
class Funnel:
    counts: dict[str, int]
    rows: dict[str, list[Lead]]
    total: int

    @property
    def booked_pct(self) -> int | None:
        done = self.counts["booked"] + self.counts["visited"]
        return round(100 * done / self.total) if self.total else None

    @property
    def visited_pct(self) -> int | None:
        done = self.counts["booked"] + self.counts["visited"]
        return round(100 * self.counts["visited"] / done) if done else None


def report(session: Session, business: Business, now_utc: datetime) -> Funnel:
    since = now_utc - WINDOW
    leads = session.exec(select(Lead).where(Lead.business_id == business.id, Lead.kind.in_(KINDS), not_test(Lead, business.id),
                                           Lead.created_at >= since).order_by(Lead.id.desc())).all()
    rows = {stage: [x for x in leads if x.stage == stage] for stage in STAGES}
    return Funnel(counts={k: len(v) for k, v in rows.items()}, rows=rows, total=len(leads))
