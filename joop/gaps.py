"""Empty slots in the week ahead, and the customers to invite into them.

The one move that turns an AI administrator from a saving into revenue (docs: «Joop AI — стратегия с нуля»,
"Пустые окна"): instead of waiting for someone to write, the business fills next week's free times with its own
regulars. Code lists who is due — the service's repeat interval has passed, or a regular has not been seen for
a month — who has no upcoming booking, did not opt out and has not been invited since their last visit in the last
two weeks, from here or by the automatic invitation to come again (joop/followups.py); for each, a drafted message
with the two nearest free times, preferring the specialist they last saw. The owner sends one at a time or all at
once; WhatsApp and Instagram customers outside the 24-hour window are listed as calls, with the phone, because no
message can reach them. Nothing goes out without a click. The Altegio marketplace's free "who to invite" app only
prints the list; Joop also sends.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func
from sqlmodel import Session, select

from .followups import _kyrgyz, _service_for, can_write, deliver_to_chat, invited_lately
from .niches import get_pack
from .models import Booking, Business, Conversation, Service, Slot, Staff
from . import samples
from .slots import free_slots, lead_for
from .stats import is_test, not_test, real_conversation
from .timeutil import fmt_slot, local_to_utc

if TYPE_CHECKING:
    from .runtime import Runtime

DAYS = 7
ABSENT_DAYS = 30  # a regular not seen this long is worth a message even without a service interval
MIN_VISITS = 2  # ...if they came at least twice
LIMIT = 30
_DIGITS = re.compile(r"\D")


@dataclass
class Candidate:
    conversation_id: int
    name: str
    phone: str
    channel: str
    reason: str
    service: str
    staff: str
    last_visit: datetime
    reachable: bool
    slots: list[tuple[datetime, str]] = field(default_factory=list)
    text: str = ""


@dataclass
class Day:
    date: datetime
    free: int
    total: int


def week(session: Session, business: Business, now_local: datetime) -> list[Day]:
    """Free and total slots per day for the next seven days: only the times customers can book. The sign-up example's
    people are nobody (the AI never offers or books them), so their times are left out, as on the dashboard."""
    start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    example = samples.example_staff_ids(session, business)
    rows = session.exec(select(Slot.start, Slot.status).join(Staff, Staff.id == Slot.staff_id).where(
        Slot.business_id == business.id, Staff.active == True, Slot.start >= now_local,  # noqa: E712
        Slot.start < start + timedelta(days=DAYS), Slot.staff_id.not_in(example or {0}),
    )).all()
    days = []
    for i in range(DAYS):
        day = start + timedelta(days=i)
        on_day = [st for at, st in rows if at.date() == day.date()]
        if on_day:
            days.append(Day(day, sum(1 for st in on_day if st == "free"), len(on_day)))
    return days


def _key(phone: str) -> str:
    d = _DIGITS.sub("", phone or "")[-9:]
    return d if len(d) == 9 else ""


def _text(business: Business, name: str, service: str, staff: str, slots: list[tuple[datetime, str]], kyrgyz: bool) -> str:
    times = " или ".join(fmt_slot(at) for at, _ in slots)
    who = staff or (slots[0][1] if slots else "")
    title = business.name if "«" in business.name else f"«{business.name}»"
    place = get_pack(business.niche).books_places  # a table or a room: «бронь», and no master at it
    if kyrgyz:  # not «салонунда … чеберде»: a clinic is no salon, a karaoke room no master. проверить носителю
        head = f"Саламатсызбы, {name}! " if name else "Саламатсызбы! "
        ask = ("Сизге брондоп коёюнбу? " if place
               else f"«{service}» кызматына жазып коёюнбу? " if service else "Жазып коёюнбу? ")
        return (head + f"{title}{(' — ' + who) if who else ''}: бош убакыт бар — {times}. " + ask
                + "«Ооба» деп же башка ыңгайлуу убакытты жазыңыз.")
    head = f"Здравствуйте, {name}! " if name else "Здравствуйте! "
    if place:
        return (head + f"В {title} есть свободное время{(' — ' + who) if who else ''}: {times}. "
                + "Забронировать для вас? Напишите «да» или другое удобное время.")
    return (head + f"В {title} есть свободное время{(' у ' + who) if who else ''}: {times}. "
            + (f"Записать вас на «{service}»? " if service else "Записать вас? ") + "Напишите «да» или другое удобное время.")


def candidates(session: Session, business: Business, now_local: datetime) -> list[Candidate]:
    today = now_local.date()
    now_utc = local_to_utc(now_local, business.timezone)
    services = list(session.exec(select(Service).where(Service.business_id == business.id)).all())
    staff_ids = {s.name: s.id for s in session.exec(select(Staff).where(Staff.business_id == business.id, Staff.active == True)).all()}  # noqa: E712
    example = frozenset(samples.example_staff_ids(session, business))  # sign-up example people: no invitations to them
    lead = lead_for(business)
    bookings = session.exec(select(Booking).where(
        Booking.business_id == business.id, Booking.status == "booked", not_test(Booking, business.id),
    ).order_by(Booking.start.desc())).all()
    by_phone: dict[str, list[Booking]] = {}
    for b in bookings:
        key = _key(b.customer_phone) or (f"conv:{b.conversation_id}" if b.conversation_id else "")
        if key:
            by_phone.setdefault(key, []).append(b)
    out: list[Candidate] = []
    for key, rows in by_phone.items():
        if any(b.start >= now_local for b in rows):
            continue  # already coming
        last = rows[0]
        if last.conversation_id is None:
            continue  # no chat to write to (a booking made in the panel by phone)
        conv = session.get(Conversation, last.conversation_id)
        if conv is None or is_test(conv) or conv.silenced:
            continue
        # One invitation since their last visit, then two weeks of quiet: this page's own, or the automatic one to
        # come again (joop/followups.py). An invitation they answered with a visit is not counted.
        visit_utc = local_to_utc(last.start, business.timezone)
        if invited_lately(conv.invited_at, visit_utc, now_utc) or any(invited_lately(b.return_sent_at, visit_utc, now_utc) for b in rows):
            continue
        service = _service_for([s for s in services if s.repeat_days > 0], last)
        days_ago = (today - last.start.date()).days
        if service is not None and days_ago + DAYS >= service.repeat_days:
            reason = f"пора: {service.name} раз в {service.repeat_days} дн., прошло {days_ago}"
            service_name = service.name
        elif days_ago >= ABSENT_DAYS and len(rows) >= MIN_VISITS:
            reason = f"давно не был(а): {days_ago} дн., визитов {len(rows)}"
            service_name = last.service or ""
        else:
            continue
        staff_id = staff_ids.get(last.staff_name or "")
        pair = (free_slots(session, business.id, now_local, days=DAYS, limit=2, staff_id=staff_id, lead_minutes=lead)
                if staff_id and staff_id not in example else [])
        if not pair:
            pair = free_slots(session, business.id, now_local, days=DAYS, limit=2, exclude_staff=example, lead_minutes=lead)
        if not pair:
            continue  # nothing to invite into
        slots = [(slot.start, st.name) for slot, st in pair]
        reachable = can_write(conv.channel, conv.chat_id, conv.last_customer_at, now_utc)
        name = conv.customer_name or last.customer_name or ""
        out.append(Candidate(conversation_id=conv.id, name=name, phone=last.customer_phone or conv.customer_phone, channel=conv.channel,
                             reason=reason, service=service_name, staff=last.staff_name if staff_id else "", last_visit=last.start,
                             reachable=reachable, slots=slots,
                             text=_text(business, name, service_name, last.staff_name if staff_id else "", slots, _kyrgyz(session, conv.id))))
        if len(out) >= LIMIT:
            break
    out.sort(key=lambda c: (not c.reachable, c.last_visit))
    return out


def send(session: Session, rt: "Runtime", business: Business, cand: Candidate, now_utc: datetime) -> bool:
    conv = session.get(Conversation, cand.conversation_id)
    ok = deliver_to_chat(session, rt, business, conv, cand.text, now_utc, unasked=True)
    if ok:
        conv.invited_at = now_utc
        session.add(conv)
    return ok


def week_numbers(session: Session, business: Business, since_utc: datetime) -> tuple[int, int]:
    """Invitations sent in the period, and how many of those customers booked afterwards."""
    convs = session.exec(select(Conversation).where(
        Conversation.business_id == business.id, Conversation.invited_at >= since_utc, real_conversation(),
    )).all()
    booked = sum(session.exec(select(func.count()).select_from(Booking).where(
        Booking.conversation_id == c.id, Booking.created_at >= c.invited_at)).one() > 0 for c in convs)
    return len(convs), booked

