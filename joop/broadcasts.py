"""Broadcasts: one message from the business to a group of its customers.

Groups come from what the system already knows: who wrote, who came, who has not been back for a while,
who had a given service, who wrote but never booked — and in a sphere that takes orders, who ordered, who has
not ordered for a while, who wrote but never ordered; in a hotel or a yurt camp the visits are the stays. A message goes only where the channel allows a
message the business starts: Telegram any time; WhatsApp and Instagram within 24 hours of the customer's
last message (outside it Meta wants a paid, pre-approved template, so those customers are counted and left
out). The web chat has no address to write to later, so its visitors are not in any group.

Rules that keep it from turning into spam:
- every message ends with how to unsubscribe, and "стоп" after a broadcast (or "отписаться" any time)
  turns broadcasts off for that customer, along with everything else the business sends unasked;
  "подписаться" turns them back on;
- at most one broadcast a day per business;
- sending happens only between SEND_HOURS local time, BATCH messages per scheduler tick, so a long list
  does not hit Telegram's limits or wake anybody at night;
- the owner sees the count before sending and can send a test to their own Telegram first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlmodel import Session, select

from .followups import SERVICE_WINDOW, _kyrgyz, deliver_to_chat
from .channels.telegram import is_personal
from .lang import is_kyrgyz_message
from .models import Booking, Broadcast, BroadcastDelivery, Business, Conversation, Order, Stay, StockWatch
from .niches import get_pack
from .timeutil import utc_to_local
from .customers import key_of
from .stats import not_test, real_conversation

if TYPE_CHECKING:
    from .runtime import Runtime

CHANNELS = ("telegram", "whatsapp", "instagram")  # web chat visitors cannot be reached later
WINDOW_CHANNELS = ("whatsapp", "instagram")
MAX_TEXT = 1000
MIN_GAP = timedelta(hours=24)
SEND_HOURS = (10, 20)  # local time: from 10:00 to 19:59
BATCH = 100  # messages per business per scheduler tick
LAPSED_DAYS = 60

SEGMENTS = {
    "all": "Все, кто писал",
    "visited": "Были у нас",
    "lapsed": "Давно не были",
    "service": "Были на услуге",
    "no_booking": "Писали, но не записались",
    "ordered": "Заказывали у нас",
    "lapsed_order": "Давно не заказывали",
    "no_order": "Писали, но не заказали",
}
BOOKING_SEGMENTS = {"visited", "lapsed", "service", "no_booking"}
STAY_SEGMENTS = {"visited", "lapsed", "no_booking"}  # a hotel's, a yurt camp's, a car hire's, a hall's: from stays
ORDER_SEGMENTS = {"ordered", "lapsed_order", "no_order"}
LAPSING = {"lapsed", "lapsed_order"}  # the owner says after how many days

FOOTER = "Чтобы не получать такие сообщения, ответьте «стоп»."
FOOTER_KY = "Мындай кабарларды албаш үчүн «стоп» деп жазыңыз."
OPT_OUT_REPLY = "Готово, больше не будем присылать рассылки. На вопросы отвечу как обычно."
OPT_OUT_REPLY_KY = "Макул, мындан ары кабар жибербейбиз. Суроолоруңузга мурдагыдай жооп берем."
OPT_IN_REPLY = "Готово, будем присылать новости и акции. Чтобы отписаться, ответьте «стоп»."
OPT_IN_REPLY_KY = "Макул, жаңылыктарды жана акцияларды жиберип турабыз. Баш тартуу үчүн «стоп» деп жазыңыз."

STOP_ALWAYS = {"отписаться", "отписка", "отпишите", "отпишите меня", "unsubscribe"}
STOP_KY = {"токто", "токтот", "токтотуңуз", "жибербеңиз", "керек эмес"}
STOP_AFTER_BROADCAST = {"стоп", "stop", "хватит", "не присылайте", "не пишите"} | STOP_KY
NO_THANKS = {"керек эмес"}  # to «Записать вас снова?» it is «не надо», not «больше не пишите»: counts only after a text offering «стоп»
START = {"подписаться", "subscribe", "возобновить рассылку"}
_NOT_WORD = re.compile(r"[^\w\s]")
_SPACES = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _SPACES.sub(" ", _NOT_WORD.sub(" ", (text or "").lower().replace("ё", "е"))).strip()


def opt_change(session: Session, conv: Conversation, text: str, said_before: datetime | None) -> bool | None:
    """True: the customer unsubscribes; False: subscribes again; None: the message is about something else.

    A bare «стоп» in the middle of a booking means «wait». It answers the business in two cases:
    - it is the customer's next word after what they did not ask for: a rating request, an invitation, the one
      follow-up, «снова в наличии» (`said_before`: when they last wrote before this message);
    - a text sent to this chat offered that word: a broadcast, a reminder to reorder, «напишем, когда появится»
      while that promise is open. Then it counts whatever was said in between.
    """
    t = _norm(text)
    if t in START:
        return False
    if t in STOP_ALWAYS:
        return True
    if t not in STOP_AFTER_BROADCAST or conv.id is None:
        return None
    if t not in NO_THANKS and conv.unasked_at is not None and (said_before is None or conv.unasked_at >= said_before):
        return True
    offered = (
        select(BroadcastDelivery.id).where(BroadcastDelivery.conversation_id == conv.id, BroadcastDelivery.status == "sent"),
        select(Order.id).where(Order.conversation_id == conv.id, Order.reminder_ok),  # joop/reorders.py
        select(StockWatch.id).where(StockWatch.conversation_id == conv.id, StockWatch.notified_at.is_(None)),  # joop/restock.py
    )
    return True if any(session.exec(query).first() is not None for query in offered) else None


def opt_reply(opted_out: bool, text: str) -> str:
    kyrgyz = _norm(text) in STOP_KY or is_kyrgyz_message(text)
    if opted_out:
        return OPT_OUT_REPLY_KY if kyrgyz else OPT_OUT_REPLY
    return OPT_IN_REPLY_KY if kyrgyz else OPT_IN_REPLY


def segments_for(what) -> dict[str, str]:
    """The groups a business can write to, with its own words. `what` is the sphere's Pack: visits where customers
    book a time («не записались»; a table or a room: «не забронировали»), stays where they book rooms, orders where
    they order; a mixed café gets both. A bool is the old call: True for a booking sphere's groups."""
    if isinstance(what, bool):
        return {k: v for k, v in SEGMENTS.items() if k == "all" or (what and k in BOOKING_SEGMENTS)}
    out = {"all": SEGMENTS["all"]}
    if what.has("booking"):
        out.update({k: SEGMENTS[k] for k in ("visited", "lapsed", "service", "no_booking")})
        if what.books_places:
            out["no_booking"] = "Писали, но не забронировали"
    elif what.has("stay"):
        out.update({"visited": SEGMENTS["visited"], "lapsed": SEGMENTS["lapsed"], "no_booking": "Писали, но не забронировали"})
    if what.has("order"):
        out.update({k: SEGMENTS[k] for k in ("ordered", "lapsed_order", "no_order")})
    return out


def segment_label(b: Broadcast, pack=None) -> str:
    label = (segments_for(pack) if pack is not None else SEGMENTS).get(b.segment) or SEGMENTS.get(b.segment, b.segment)
    if b.segment in LAPSING:
        return f"{label} {b.segment_arg}+ дней"
    if b.segment == "service":
        return f"{label} «{b.segment_arg}»"
    return label


# --- who is in a group -------------------------------------------------------------------------


def _group(session: Session, business: Business, segment: str, arg: str, now_utc: datetime) -> list[Conversation]:
    """Conversations in the group, unsubscribed ones included (the preview counts them)."""
    convs = list(session.exec(select(Conversation).where(
        Conversation.business_id == business.id, Conversation.channel.in_(CHANNELS), real_conversation(),
        Conversation.last_customer_at != None,  # noqa: E711  (someone actually wrote)
    ).order_by(Conversation.id)).all())
    if segment == "all":
        return convs
    now_local = utc_to_local(now_utc, business.timezone)
    pack = get_pack(business.niche)
    people = _People({c.id: key_of(c.customer_phone, c.channel, c.chat_id) or f"conv:{c.id}" for c in convs})
    if segment in ORDER_SEGMENTS:
        keep = _by_orders(session, business, segment, arg, now_utc, people)
    elif segment in STAY_SEGMENTS and pack.has("stay") and not pack.has("booking"):
        keep = _by_stays(session, business, segment, arg, now_local, people, pack.by_day)
    elif segment in BOOKING_SEGMENTS:
        keep = _by_bookings(session, business, segment, arg, now_local, people)
    else:
        return []
    return [c for c in convs if people.person[c.id] in keep]


@dataclass
class _People:
    """Who is who among the group's chats, as the customer card counts them (joop/customers.py): a person is the
    phone's last nine digits, else the chat itself. A booking, a stay or an order is its chat's person's and its
    phone's: one staff made by phone in the panel or the app has no chat (a hotel guest who wrote in Telegram and was
    booked by phone was «Писали, но не забронировали»), and two chats with one phone are one customer."""
    person: dict[int, str]  # conversation id -> person

    def of(self, conversation_id: int | None, phone: str | None) -> set[str]:
        out = {self.person[conversation_id]} if conversation_id in self.person else set()
        digits = key_of(phone)
        return out | {digits} if digits else out

    @property
    def everyone(self) -> set[str]:
        return set(self.person.values())


def _by_bookings(session: Session, business: Business, segment: str, arg: str, now_local: datetime,
                 people: _People) -> set[str]:
    """Who came (a booking whose time has passed), who has not come for `arg` days and has nothing booked ahead, who
    had a service, who wrote and never booked (a cancelled booking counts as one: they did book)."""
    rows = session.exec(select(Booking.conversation_id, Booking.customer_phone, Booking.start, Booking.service,
                               Booking.status).where(Booking.business_id == business.id, not_test(Booking, business.id))).all()
    if segment == "no_booking":
        return people.everyone - {p for r in rows for p in people.of(r[0], r[1])}
    booked = [r for r in rows if r[4] == "booked"]
    past = [r for r in booked if r[2] < now_local]
    if segment == "visited":
        return {p for r in past for p in people.of(r[0], r[1])}
    if segment == "service":
        name = arg.strip().lower()
        return {p for r in past if name and name in (r[3] or "").lower() for p in people.of(r[0], r[1])}
    last: dict[str, datetime] = {}
    for r in past:
        for p in people.of(r[0], r[1]):
            last[p] = max(last.get(p, r[2]), r[2])
    upcoming = {p for r in booked if r[2] >= now_local for p in people.of(r[0], r[1])}
    since = now_local - timedelta(days=_days(arg))
    return {p for p, start in last.items() if start < since and p not in upcoming}


def _by_orders(session: Session, business: Business, segment: str, arg: str, now_utc: datetime, people: _People) -> set[str]:
    """Who ordered (a cancelled order is none), who has not ordered for `arg` days and has nothing on its way, who
    wrote and never ordered."""
    rows = session.exec(select(Order.conversation_id, Order.customer_phone, Order.created_at, Order.status).where(
        Order.business_id == business.id, not_test(Order, business.id))).all()
    placed = [r for r in rows if r[3] != "cancelled"]
    if segment == "no_order":
        return people.everyone - {p for r in placed for p in people.of(r[0], r[1])}
    if segment == "ordered":
        return {p for r in placed for p in people.of(r[0], r[1])}
    last: dict[str, datetime] = {}
    for r in placed:
        for p in people.of(r[0], r[1]):
            last[p] = max(last.get(p, r[2]), r[2])
    # on its way: an order staff accepted or sent. One nobody moved from «Новый» is an old order once the days have
    # passed (as joop/reorders.py reads it): where staff never press the statuses the group was always empty
    on_the_way = {p for r in placed if r[3] in ("accepted", "sent") for p in people.of(r[0], r[1])}
    since = now_utc - timedelta(days=_days(arg))
    return {p for p, at in last.items() if at < since and p not in on_the_way}


def _by_stays(session: Session, business: Business, segment: str, arg: str, now_local: datetime, people: _People,
              hall: bool) -> set[str]:
    """A hotel's visits are its stays: who stayed (the check-in day came; a hall's event, the day after it, as the
    customer card and the funnel count it), who has not been for `arg` days and has no stay ahead, who wrote and
    never booked one."""
    rows = session.exec(select(Stay.conversation_id, Stay.customer_phone, Stay.check_in, Stay.check_out, Stay.status).where(
        Stay.business_id == business.id, not_test(Stay, business.id))).all()
    if segment == "no_booking":
        return people.everyone - {p for r in rows for p in people.of(r[0], r[1])}
    today = now_local.date()
    booked = [r for r in rows if r[4] == "booked"]
    came = [r for r in booked if (r[3] if hall else r[2]) <= today]
    if segment == "visited":
        return {p for r in came for p in people.of(r[0], r[1])}
    last: dict[str, object] = {}
    for r in came:
        for p in people.of(r[0], r[1]):
            last[p] = max(last.get(p, r[2]), r[2])
    ahead = {p for r in booked if (r[3] if hall else r[2]) > today for p in people.of(r[0], r[1])}
    since = today - timedelta(days=_days(arg))
    return {p for p, day in last.items() if day < since and p not in ahead}


def _days(arg: str) -> int:
    try:
        return max(7, min(int(arg), 730))
    except (TypeError, ValueError):
        return LAPSED_DAYS


NAMES = {"telegram": "Telegram", "whatsapp": "WhatsApp", "instagram": "Instagram"}


def connected(business: Business, channel: str) -> bool:
    """The channel can send now: the same fields Runtime.channel_client needs (no client, nothing is delivered)."""
    if channel == "telegram":
        return bool(business.telegram_bot_token)
    if channel == "whatsapp":
        return bool(business.wa_phone_number_id and business.wa_access_token)
    if channel == "instagram":
        return bool(business.ig_account_id and business.ig_access_token)
    return False


def _in_window(conv: Conversation, now_utc: datetime) -> bool:
    return bool(conv.last_customer_at and now_utc - conv.last_customer_at < SERVICE_WINDOW)


def _reachable(business: Business, conv: Conversation, now_utc: datetime) -> bool:
    if is_personal(conv.chat_id):
        return False  # the owner's personal Telegram: a broadcast would go out under their name, friends included
    if not connected(business, conv.channel):
        return False  # «Отключить бота», WhatsApp or Instagram not connected: nothing would go out
    return conv.channel == "telegram" or (conv.channel in WINDOW_CHANNELS and _in_window(conv, now_utc))


@dataclass
class Preview:
    telegram: int = 0
    window: int = 0  # WhatsApp and Instagram customers who wrote within the last 24 hours
    outside: int = 0  # WhatsApp and Instagram customers outside the window: they will not get it
    opted_out: int = 0
    off: int = 0  # customers of a channel that is not connected: they will not get it either
    off_channels: set[str] = field(default_factory=set)

    @property
    def off_names(self) -> str:
        return ", ".join(NAMES[c] for c in NAMES if c in self.off_channels)

    @property
    def reachable(self) -> int:
        return self.telegram + self.window


def preview(session: Session, business: Business, segment: str, arg: str, now_utc: datetime) -> Preview:
    p = Preview()
    for c in _group(session, business, segment, arg, now_utc):
        if c.silenced:
            p.opted_out += 1
        elif is_personal(c.chat_id):
            continue  # never broadcast to (see _reachable), so not counted at all
        elif c.channel in WINDOW_CHANNELS and not _in_window(c, now_utc):
            p.outside += 1
        elif not connected(business, c.channel):
            p.off += 1
            p.off_channels.add(c.channel)
        elif c.channel == "telegram":
            p.telegram += 1
        else:
            p.window += 1
    return p


def opted_out_count(session: Session, business: Business) -> int:
    return len(session.exec(select(Conversation.id).where(
        Conversation.business_id == business.id, Conversation.broadcast_opt_out == True)).all())  # noqa: E712


# --- starting and sending ----------------------------------------------------------------------


def compose(b: Broadcast, kyrgyz: bool) -> str:
    ky = kyrgyz and bool(b.text_ky)
    return f"{b.text_ky if ky else b.text}\n\n{FOOTER_KY if ky else FOOTER}"


def next_allowed(session: Session, business: Business) -> datetime | None:
    """When the next broadcast may start (UTC), counted from the last one that sent anything; None if none did."""
    last = session.exec(select(Broadcast).where(
        Broadcast.business_id == business.id, (Broadcast.sent > 0) | (Broadcast.status == "sending"),
    ).order_by(Broadcast.created_at.desc())).first()
    return last.created_at + MIN_GAP if last else None


def start(session: Session, business: Business, text: str, text_ky: str, segment: str, arg: str, books,
          now_utc: datetime) -> tuple[Broadcast | None, str]:
    """Create the broadcast and its recipients. Returns (broadcast, "") or (None, reason in Russian)."""
    text, text_ky = (text or "").strip(), (text_ky or "").strip()
    if not text:
        return None, "Напишите текст рассылки."
    if len(text) > MAX_TEXT or len(text_ky) > MAX_TEXT:
        return None, f"Текст длиннее {MAX_TEXT} символов — сократите его."
    if segment not in segments_for(books):
        return None, "Выберите группу клиентов."
    if segment == "service" and not arg.strip():
        return None, "Выберите услугу."
    allowed = next_allowed(session, business)
    if allowed and allowed > now_utc:
        when = utc_to_local(allowed, business.timezone).strftime("%d.%m %H:%M")
        return None, f"Рассылка — не чаще раза в сутки, чтобы клиенты не отписывались. Следующую можно с {when}."
    people = [c for c in _group(session, business, segment, arg, now_utc)
              if not c.silenced and _reachable(business, c, now_utc)]
    if not people:
        return None, "В этой группе сейчас некому отправить."
    arg = str(_days(arg)) if segment in LAPSING else arg.strip()[:120] if segment == "service" else ""
    b = Broadcast(business_id=business.id, text=text, text_ky=text_ky, segment=segment, segment_arg=arg,
                  total=len(people), created_at=now_utc)
    session.add(b)
    session.flush()
    for c in people:
        session.add(BroadcastDelivery(broadcast_id=b.id, conversation_id=c.id))
    return b, ""


def cancel(session: Session, b: Broadcast, now_utc: datetime) -> None:
    if b.status != "sending":
        return
    for d in session.exec(select(BroadcastDelivery).where(BroadcastDelivery.broadcast_id == b.id,
                                                          BroadcastDelivery.status == "pending")).all():
        d.status = "skipped"
        session.add(d)
        b.skipped += 1
    b.status, b.finished_at = "cancelled", now_utc
    session.add(b)


def finished_note(b: Broadcast) -> str:
    note = f"Рассылка «{b.text[:60]}{'…' if len(b.text) > 60 else ''}» отправлена: получили {b.sent} из {b.total}."
    if b.skipped:
        note += (f" Не дошло {b.skipped}: клиент отписался, в WhatsApp и Instagram прошло больше суток "
                 "с его сообщения, или клиент заблокировал бота.")
    return note


def send_due(session: Session, rt: "Runtime", business: Business, now_utc: datetime) -> dict:
    """Send the next batch of every running broadcast; report what finished."""
    hour = utc_to_local(now_utc, business.timezone).hour
    if not SEND_HOURS[0] <= hour < SEND_HOURS[1]:
        return {}
    running = session.exec(select(Broadcast).where(Broadcast.business_id == business.id, Broadcast.status == "sending")
                           .order_by(Broadcast.id)).all()
    budget, sent, notes = BATCH, 0, []
    for b in running:
        batch = session.exec(select(BroadcastDelivery).where(
            BroadcastDelivery.broadcast_id == b.id, BroadcastDelivery.status == "pending",
        ).order_by(BroadcastDelivery.id).limit(budget)).all()
        for d in batch:
            conv = session.get(Conversation, d.conversation_id)
            ok = bool(conv) and not conv.silenced and deliver_to_chat(
                session, rt, business, conv, compose(b, _kyrgyz(session, conv.id)), now_utc)
            d.status, d.sent_at = ("sent", now_utc) if ok else ("skipped", None)
            session.add(d)
            if ok:
                b.sent += 1
                sent += 1
            else:
                b.skipped += 1
        budget -= len(batch)
        left = session.exec(select(BroadcastDelivery.id).where(BroadcastDelivery.broadcast_id == b.id,
                                                               BroadcastDelivery.status == "pending")).first()
        if left is None:
            b.status, b.finished_at = "done", now_utc
            notes.append(finished_note(b))
        session.add(b)
        if budget <= 0:
            break
    if notes:
        from .dispatch import notify_admins

        notify_admins(rt, business, notes, session=session)
    return {"sent": sent, "finished": len(notes)} if sent or notes else {}
