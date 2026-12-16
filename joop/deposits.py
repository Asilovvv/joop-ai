"""Prepayment for a booking, asked in the chat right after the AI books.

The business sets the amount, how to pay (bank transfer by phone number, a payment link or QR from its bank)
and how many hours the customer has. Joop does not take the money: it tells the customer how to pay, takes
"оплатил" or a photo of the receipt as "please check", and staff mark the payment in the panel. If nothing
comes by the deadline, staff are told, or, when the business chose so, the booking is released and the
customer is told why.

Booking.deposit_status: "" (not asked) | awaiting | check (customer says paid) | paid | overdue (staff told)
| expired (released automatically).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import update as sa_update
from sqlmodel import Session, select

from .channels.base import IncomingMessage
from .followups import _kyrgyz, deliver_to_chat
from .lang import is_kyrgyz_message
from .models import Booking, Business, Conversation, Slot
from .niches import get_pack
from .slots import release_slot, seats_needed
from .stats import TEST_CHANNEL
from .timeutil import fmt_slot, local_to_utc, utc_to_local

if TYPE_CHECKING:
    from .runtime import Runtime

MAX_HOURS = 48
BEFORE_START = timedelta(hours=1)  # the deadline is never later than an hour before the visit
MIN_TIME = timedelta(minutes=20)  # less time than this to pay: do not ask, the visit is too soon
RECEIPTS = {"фото", "файл"}  # media labels that can be a receipt
_PAID = re.compile(r"\b(оплатил[аи]?|оплачено|оплата\s+(прошла|отправлена)|перев[её]л[аи]?|скинул[аи]?|"
                   r"отправил[аи]?\s+(деньги|оплату|предоплату|чек)|төлөдүм|төлөп\s+койдум|которуп\s+койдум|"
                   r"акча\s+жибердим)\b", re.I)
OPEN = ("awaiting", "overdue")


def says_paid(text: str) -> bool:
    """A short statement like "оплатила" or "перевёл, проверьте" — not a question like "а как оплатить?"."""
    t = (text or "").strip()
    return 0 < len(t) <= 60 and "?" not in t and bool(_PAID.search(t))


def enabled(business: Business) -> bool:
    return business.deposit_amount > 0 and bool(business.deposit_details.strip())


def _when(dt_local: datetime, now_local: datetime) -> str:
    return f"{dt_local:%H:%M}" if dt_local.date() == now_local.date() else f"{dt_local:%d.%m %H:%M}"


def require(business: Business, booking: Booking, now_utc: datetime) -> bool:
    """Mark a fresh AI booking as waiting for prepayment. False when it is off or the visit is too soon."""
    if not enabled(business):
        return False
    hours = max(1, min(business.deposit_hours or 2, MAX_HOURS))
    deadline = min(now_utc + timedelta(hours=hours), local_to_utc(booking.start, business.timezone) - BEFORE_START)
    if deadline - now_utc < MIN_TIME:
        return False
    booking.deposit_due, booking.deposit_status, booking.deposit_deadline = business.deposit_amount, "awaiting", deadline
    return True


def _amount(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def reply_line(business: Business, booking: Booking, now_utc: datetime, kyrgyz: bool) -> str:
    if booking.deposit_status != "awaiting" or booking.deposit_deadline is None:
        return ""
    now_local = utc_to_local(now_utc, business.timezone)
    until = _when(utc_to_local(booking.deposit_deadline, business.timezone), now_local)
    details = business.deposit_details.strip()
    place = get_pack(business.niche).books_places  # a table or a room: «бронь»
    if kyrgyz:
        line = (f"\n\n{'Брондоону' if place else 'Жазылууну'} бекитүү үчүн {_amount(booking.deposit_due)} сом алдын ала "  # проверить носителем
                f"төлөө керек. Кантип төлөө: {details}. {until} чейин төлөп, чекти (скриншот) ушул жерге жибериңиз.")
        return line + (" Төлөнбөсө, убакыт бошотулат." if business.deposit_auto_cancel else "")
    line = (f"\n\nЧтобы закрепить {'бронь' if place else 'запись'}, нужна предоплата {_amount(booking.deposit_due)} сом. "
            f"Как оплатить: {details}. Оплатите до {until} и пришлите сюда чек (скриншот).")
    return line + (" Без предоплаты время освободится." if business.deposit_auto_cancel else "")


def note_line(business: Business, booking: Booking) -> str:
    if booking.deposit_status != "awaiting" or booking.deposit_deadline is None:
        return ""
    until = utc_to_local(booking.deposit_deadline, business.timezone)
    return f"Ждём предоплату {_amount(booking.deposit_due)} сом до {until:%d.%m %H:%M}."


def prompt_line(business: Business) -> str:
    """For the model: it must not invent payment details, and it can answer "нужна ли предоплата?"."""
    if not enabled(business):
        return ""
    return (f"Для записи нужна предоплата {_amount(business.deposit_amount)} сом. Как и до какого времени оплатить, "
            "система напишет клиенту сама сразу после записи — реквизиты сам не называй и не придумывай.")


# --- the customer says they paid ---------------------------------------------------------------


@dataclass
class Captured:
    reply: str
    note: str


def capture(session: Session, business: Business, conv: Conversation, incoming: IncomingMessage, text: str,
            now_utc: datetime) -> Captured | None:
    """A receipt photo or "оплатил(а)" while a booking of this chat waits for prepayment."""
    is_receipt = incoming.kind == "media" and incoming.media_label in RECEIPTS
    if not (is_receipt or (incoming.kind == "text" and says_paid(text))):
        return None
    booking = session.exec(select(Booking).where(
        Booking.conversation_id == conv.id, Booking.status == "booked", Booking.deposit_status.in_(OPEN),
    ).order_by(Booking.id.desc())).first()
    if booking is None:
        return None
    booking.deposit_status = "check"
    session.add(booking)
    kyrgyz = is_kyrgyz_message(text) or _kyrgyz(session, conv.id)
    place = get_pack(business.niche).books_places  # a table or a room: «бронь», as the deposit's request said
    if place:  # проверить носителю: «брондооңузду ырастайт»
        reply = ("Рахмат! Администратор төлөмдү текшерип, брондооңузду ырастайт." if kyrgyz
                 else "Спасибо! Администратор проверит оплату и подтвердит бронь.")
    else:
        reply = ("Рахмат! Администратор төлөмдү текшерип, жазылууңузду ырастайт." if kyrgyz
                 else "Спасибо! Администратор проверит оплату и подтвердит запись.")
    what = "прислал(а) чек" if is_receipt else f"пишет: «{(text or '')[:80]}»"
    note = (f"Предоплата: {booking.customer_name}, {booking.customer_phone} {what} по {'брони' if place else 'записи'} "
            f"{fmt_slot(booking.start)}. "
            f"Проверьте поступление {_amount(booking.deposit_due)} сом и отметьте в панели («Записи» → «Предоплата получена»).")
    return Captured(reply=reply, note=note)


# --- staff and the deadline --------------------------------------------------------------------


def mark_paid(session: Session, rt: "Runtime", business: Business, booking: Booking, now_utc: datetime) -> bool | None:
    """Staff saw the money. Tell the customer; returns whether the message went out, or None when the booking
    is no longer waiting (the scheduler released it a moment ago, or another staff member already marked it)."""
    changed = session.exec(sa_update(Booking).where(
        Booking.id == booking.id, Booking.status == "booked", Booking.deposit_status.in_(["awaiting", "check", "overdue"]),
    ).values(deposit_status="paid")).rowcount
    if not changed:
        return None
    session.refresh(booking)
    conv = session.get(Conversation, booking.conversation_id) if booking.conversation_id else None
    if conv is None:
        return False
    text = (f"Алдын ала төлөм келди, рахмат! Сизди {fmt_slot(booking.start)} күтөбүз." if _kyrgyz(session, conv.id)
            else f"Предоплата получена, спасибо! Ждём вас {fmt_slot(booking.start)}.")
    return deliver_to_chat(session, rt, business, conv, text, now_utc)


def _release(session: Session, booking: Booking) -> Slot | None:
    booking.status = "cancelled"
    session.add(booking)
    slot = session.get(Slot, booking.slot_id) if booking.slot_id else None
    release_slot(session, booking.slot_id, seats_needed(slot, booking.party_size) if slot else 1)
    session.flush()
    if slot is not None:
        session.refresh(slot)
    return slot


def check_deadlines(session: Session, rt: "Runtime", business: Business, now_utc: datetime) -> dict[str, int]:
    """Bookings whose prepayment did not come in time: tell staff, or release them if the business chose so."""
    late = session.exec(select(Booking).where(
        Booking.business_id == business.id, Booking.status == "booked", Booking.deposit_status == "awaiting",
        Booking.deposit_deadline <= now_utc, Booking.channel != TEST_CHANNEL,  # tests: no notes to staff
    ).order_by(Booking.id)).all()
    if not late:
        return {}
    from . import waitlist
    from .dispatch import notify_admins

    released, overdue, notes = 0, 0, []
    for booking in late:
        who = f"{booking.customer_name}, {booking.customer_phone}"
        if business.deposit_auto_cancel:
            claimed = session.exec(sa_update(Booking).where(
                Booking.id == booking.id, Booking.status == "booked", Booking.deposit_status == "awaiting",
            ).values(deposit_status="expired")).rowcount
            if not claimed:
                continue  # staff marked it paid between the query and now
            session.refresh(booking)
            slot = _release(session, booking)
            conv = session.get(Conversation, booking.conversation_id) if booking.conversation_id else None
            kyrgyz = bool(conv) and _kyrgyz(session, conv.id)
            if get_pack(business.niche).books_places:  # as confirm.release_text says it; проверить носителю
                text = (f"Алдын ала төлөм келген жок, ошондуктан {fmt_slot(booking.start)} брондоо алынып салынды. "
                        "Кааласаңыз, кайра брондойм — ыңгайлуу убакытты жазыңыз." if kyrgyz else
                        f"Предоплата не поступила, поэтому бронь на {fmt_slot(booking.start)} снята. "
                        "Если хотите, забронирую снова — напишите удобное время.")
            else:
                text = (f"Алдын ала төлөм келген жок, ошондуктан {fmt_slot(booking.start)} убактысы бошотулду. "
                        "Кааласаңыз, кайра жазам — ыңгайлуу убакытты жазыңыз." if kyrgyz else
                        f"Предоплата не поступила, поэтому время {fmt_slot(booking.start)} освобождено. "
                        "Если хотите, запишу снова — напишите удобное время.")
            told = deliver_to_chat(session, rt, business, conv, text, now_utc) if conv else False
            offered = waitlist.offer_freed_slot(session, rt, business, slot, now_utc) if slot is not None else 0
            notes.append(f"{'Бронь' if get_pack(business.niche).books_places else 'Запись'} снята: {who}, "
                         f"{fmt_slot(booking.start)} — предоплата не пришла к сроку."
                         + ("" if told else " Клиенту сообщите сами.")
                         + (f" Время предложено из листа ожидания: {offered}." if offered else ""))
            released += 1
        else:
            booking.deposit_status = "overdue"
            session.add(booking)
            what = "бронь" if get_pack(business.niche).books_places else "запись"  # a table or a room: as the request said
            notes.append(f"Предоплата не пришла к сроку: {who}, {what} {fmt_slot(booking.start)}. "
                         f"Свяжитесь с клиентом или отмените {what} в панели.")
            overdue += 1
    notify_admins(rt, business, notes, session=session)
    return {"released": released, "overdue": overdue}
