"""The customer card: everything the business knows about one person, assembled from what the AI already wrote down.

The CRMs an integrator sells (amoCRM, Bitrix24, МойСклад, Altéjo) all have a "work with customers" screen that a
person fills in; the integrator's own advice is "CRM нужно вести", and that is why it dies in a salon. Joop's
card is not typed by anyone: a customer is a phone (the last nine digits, as loyalty and regulars match them),
and the card is the bookings, stays, orders, ratings and dialogues the AI already stored for that phone, plus two
fields a person may add — a note and tags. Chats without a phone are listed by name under their messenger id,
so nobody is lost. The list exports to CSV for the owner's own spreadsheet.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, time

from sqlmodel import Session, select

from .models import Booking, Business, Conversation, Customer, Order, Service, Stay
from .niches import get_pack
from .stats import not_test, real_conversation
from .timeutil import utc_to_local, utcnow

_DIGITS = re.compile(r"\D")
TAG_LIMIT = 200
NOTE_LIMIT = 1000


def key_of(phone: str | None, channel: str = "", chat_id: str = "") -> str:
    """Nine digits of the phone; without a phone, the chat itself («telegram:1001»)."""
    digits = _DIGITS.sub("", phone or "")[-9:]
    if len(digits) == 9:
        return digits
    return f"{channel}:{chat_id}" if channel and chat_id else ""


@dataclass
class Card:
    key: str
    name: str = ""
    phone: str = ""
    channels: set[str] = field(default_factory=set)
    conversations: list[Conversation] = field(default_factory=list)
    bookings: list[Booking] = field(default_factory=list)
    orders: list[Order] = field(default_factory=list)
    stays: list[Stay] = field(default_factory=list)  # a hotel's or a yurt camp's nights, a car's days, a hall's date
    spend_som: int = 0
    last_contact: datetime | None = None  # UTC
    note: str = ""
    tags: str = ""
    now_local: datetime | None = None  # a visit is a booking whose time has come; later ones are upcoming
    hall: bool = False  # a hall's event counts once its day is over, as in the funnel (joop/funnel.py)

    def _done(self) -> list[Booking]:
        return [b for b in self.bookings if b.status == "booked" and (self.now_local is None or b.start <= self.now_local)]

    def _came(self) -> list[datetime]:
        """Each time the customer came: a booking whose time has come, a stay whose first day has come (a hall's
        event: the day after it, when it is over)."""
        today = self.now_local.date() if self.now_local is not None else None
        return [b.start for b in self._done()] + [
            datetime.combine(st.check_in, time()) for st in self.stays
            if st.status == "booked" and (today is None or (st.check_out if self.hall else st.check_in) <= today)]

    @property
    def visits(self) -> int:
        return len(self._came())

    @property
    def placed(self) -> list[Order]:
        """The customer's orders that stand: a shop's or a water delivery's «visits»."""
        return [o for o in self.orders if o.status != "cancelled"]

    @property
    def last_order(self) -> datetime | None:
        """When the last standing order was placed, in UTC."""
        return max((o.created_at for o in self.placed), default=None)

    @property
    def upcoming(self) -> Booking | None:
        ahead = [b for b in self.bookings if b.status == "booked" and self.now_local is not None and b.start > self.now_local]
        return min(ahead, key=lambda b: b.start) if ahead else None

    @property
    def last_visit(self) -> datetime | None:
        past = self._came()
        return max(past) if past else None

    @property
    def rating(self) -> float | None:
        marks = [b.rating for b in self.bookings if b.rating]
        return round(sum(marks) / len(marks), 1) if marks else None

    @property
    def tag_list(self) -> list[str]:
        return [t.strip() for t in self.tags.split(",") if t.strip()]


def _prices(session: Session, business_id: int) -> dict[str, int]:
    return {s.name.casefold(): s.price_value for s in session.exec(select(Service).where(
        Service.business_id == business_id, Service.price_value != None)).all()}  # noqa: E711


def cards(session: Session, business: Business) -> dict[str, Card]:
    """Every customer of the business, keyed; nothing typed by hand except notes and tags."""
    out: dict[str, Card] = {}

    def card(key: str) -> Card:
        if key not in out:
            out[key] = Card(key=key)
        return out[key]

    for conv in session.exec(select(Conversation).where(Conversation.business_id == business.id, real_conversation())).all():
        key = key_of(conv.customer_phone, conv.channel, conv.chat_id)
        if not key:
            continue
        c = card(key)
        c.conversations.append(conv)
        c.channels.add(conv.channel)
        c.name = c.name or conv.customer_name or conv.display_name
        c.phone = c.phone or conv.customer_phone
        if conv.last_customer_at and (c.last_contact is None or conv.last_customer_at > c.last_contact):
            c.last_contact = conv.last_customer_at
    by_conv = {conv.id: key for key, c in out.items() for conv in c.conversations}
    prices = _prices(session, business.id)
    for b in session.exec(select(Booking).where(Booking.business_id == business.id, not_test(Booking, business.id))).all():
        key = key_of(b.customer_phone, b.channel, "") or by_conv.get(b.conversation_id or 0, "")
        if not key:
            continue
        c = card(key)
        c.bookings.append(b)
        c.name = c.name or b.customer_name
        c.phone = c.phone or b.customer_phone
        if b.status == "booked" and b.paid_som:
            c.spend_som += b.paid_som  # what was actually paid beats the price list
        elif b.status == "booked" and b.service and b.service.casefold() in prices:
            c.spend_som += prices[b.service.casefold()]
    for o in session.exec(select(Order).where(Order.business_id == business.id, Order.status != "cancelled", not_test(Order, business.id))).all():
        key = key_of(o.customer_phone, o.channel, "") or by_conv.get(o.conversation_id or 0, "")
        if not key:
            continue
        c = card(key)
        c.orders.append(o)
        c.name = c.name or o.customer_name
        c.phone = c.phone or o.customer_phone
        c.spend_som += o.total or 0
    # A guest booked by staff from a phone call has no dialogue: the stay alone makes the card. No sum is added: a
    # room's price list line is per night and named apart from the room («Стандартный номер на двоих»).
    for st in session.exec(select(Stay).where(Stay.business_id == business.id, not_test(Stay, business.id))).all():
        key = key_of(st.customer_phone, st.channel, "") or by_conv.get(st.conversation_id or 0, "")
        if not key:
            continue
        c = card(key)
        c.stays.append(st)
        c.name = c.name or st.customer_name
        c.phone = c.phone or st.customer_phone
    for row in session.exec(select(Customer).where(Customer.business_id == business.id)).all():
        if row.key in out:
            out[row.key].note, out[row.key].tags = row.note, row.tags
    now_local = utc_to_local(utcnow(), business.timezone)
    hall = get_pack(business.niche).by_day
    for c in out.values():
        c.now_local, c.hall = now_local, hall
        c.bookings.sort(key=lambda b: b.start, reverse=True)
        c.orders.sort(key=lambda o: o.created_at, reverse=True)
        c.stays.sort(key=lambda st: st.check_in, reverse=True)
    return out


def for_staff(c: Card, staff_id: int) -> Card | None:
    """What a master's login sees of a card: her own visits and what they brought; no other masters' visits,
    no orders, no dialogues. None when the customer never came to her."""
    mine = [b for b in c.bookings if b.staff_id == staff_id]
    if not mine:
        return None
    return replace(c, bookings=mine, orders=[], stays=[], conversations=[], last_contact=None,
                   spend_som=sum(b.paid_som for b in mine if b.status == "booked"))


def listing(session: Session, business: Business, query: str = "", tag: str = "", staff_id: int | None = None) -> list[Card]:
    rows = [c for c in cards(session, business).values()
            if c.phone or c.bookings or c.orders or c.stays or c.channels - {"web"}]  # an anonymous site visitor is not a customer yet
    if staff_id:
        rows = [v for v in (for_staff(c, staff_id) for c in rows) if v is not None]  # a master's login: her own customers
    q = query.strip().casefold()
    qd = _DIGITS.sub("", query).lstrip("0")  # «0555 123» is the local way to write +996 555 123
    if q:
        rows = [c for c in rows if q in c.name.casefold() or (qd and qd in _DIGITS.sub("", c.phone))]
    if tag:
        rows = [c for c in rows if tag in c.tag_list]
    tz = business.timezone
    rows.sort(key=lambda c: (utc_to_local(c.last_contact, tz) if c.last_contact else c.last_visit or datetime.min), reverse=True)
    return rows


def save_note(session: Session, business: Business, key: str, note: str, tags: str) -> Customer:
    row = session.exec(select(Customer).where(Customer.business_id == business.id, Customer.key == key)).first()
    if row is None:
        row = Customer(business_id=business.id, key=key)
    row.note = note.strip()[:NOTE_LIMIT]
    row.tags = ", ".join(dict.fromkeys(t.strip() for t in tags.split(",") if t.strip()))[:TAG_LIMIT]
    session.add(row)
    return row


def _cell(value) -> str:
    """A cell Excel will not run as a formula: «=HYPERLINK(...)» in a note or a messenger name stays text."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def counted(pack) -> str:
    """What a customer's history counts on «Клиенты»: «visits» where customers book a time or a stay, «orders» where
    they only order (a shop's customer had «Визитов: 0» however much they bought), or nothing (a request is no visit)."""
    if pack.has("booking") or pack.has("stay"):
        return "visits"
    return "orders" if pack.has("order") else ""


def export_csv(rows: list[Card], tz: str, counts: str = "visits") -> str:
    """`counts`: what `counted` says this sphere counts; "" (a repair shop's requests) has neither visits nor orders,
    as its list and card show none."""
    from .timeutil import utc_to_local

    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    head = {"orders": ["Заказов", "Последний заказ"], "visits": ["Визитов", "Последний визит"]}.get(counts, [])
    w.writerow(["Имя", "Телефон", "Каналы", *head, "Последнее обращение", "Сумма по прайсу, сом", "Оценка", "Теги", "Заметка"])
    for c in rows:
        phone = c.phone if re.fullmatch(r"\+?[\d ()-]{5,20}", c.phone or "") else _cell(c.phone)  # a real phone stays dialable
        if counts == "orders":
            history = [len(c.placed), utc_to_local(c.last_order, tz).strftime("%d.%m.%Y") if c.last_order else ""]
        elif counts == "visits":
            history = [c.visits, c.last_visit.strftime("%d.%m.%Y") if c.last_visit else ""]
        else:
            history = []
        w.writerow([_cell(c.name), phone, ", ".join(sorted(c.channels)), *history,
                    utc_to_local(c.last_contact, tz).strftime("%d.%m.%Y") if c.last_contact else "",
                    c.spend_som, c.rating or "", _cell(c.tags), _cell(c.note)])
    return "﻿" + buf.getvalue()  # the BOM makes Excel read UTF-8
