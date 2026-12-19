"""Reply engine: one incoming message in, one reply plus side effects out.

Side effects stay in the database session passed in (messages, bookings, leads). Sending the reply
and the admin notifications happens in ``dispatch.py``, after the caller commits.
"""

from __future__ import annotations

import hmac
import logging
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

from sqlmodel import Session, select

from .. import altegio, broadcasts, confirm, confirmations, deposits, free_plan, health, owner_commands, page_booking, period_end, regulars, samples, selfservice, stock, trust, upsell, voice
from ..billing import access_ok, get_subscription
from ..catalog import CATALOG_PROMPT_LIMIT, select_relevant
from ..channels.base import IncomingMessage
from ..channels.telegram import bot_id, is_personal, split_chat_id
from ..db import free
from ..lang import (chat_is_kyrgyz, claims_confirmation, drop_claim_sentences, fix_mixed_script, is_kyrgyz_message, looks_kyrgyz,
                    adds_no_numbers, plural, same_numbers, use_kyrgyz_names)
from ..models import Booking, Business, Conversation, ConversationNote, Faq, Lead, Message, Order, OrderLine, Service, Slot, Staff, Stay
from ..niches import Pack, get_pack, joined
from ..phone import normalize_phone
from ..pricing import cost_usd, empty_usage
from ..slots import (claim_slot, free_slots, lead_for, named_time, names_a_day_or_a_time, release_slot, requested_time,
                     seats_left, seats_needed)
from ..security import new_link_code
from ..stats import is_test
from ..timeutil import fmt_slot, is_off_hours, parse_closed_dates, utc_to_local, utcnow
from .llm import AgentReply, LLMClient, response_schema
from .. import placement
from ..followups import capture_rating
from .. import area_price, intake, jobs, memberships, order_status, prescription, repeat_order, restock, routes, stays, waitlist
from .prompt import CHANNEL_LABELS, build_history, build_system_prompt

log = logging.getLogger(__name__)

HISTORY_LIMIT = 20
HISTORY_WINDOW = timedelta(hours=72)
STAFF_TAKEOVER_PAUSE = timedelta(hours=12)  # the default; each business picks its own in «Настройки»


def takeover_pause(business: Business) -> timedelta:
    """How long the AI stays out of a chat after staff answered in it: a staff reply extends it again."""
    return timedelta(minutes=business.takeover_minutes) if business.takeover_minutes and business.takeover_minutes > 0 \
        else STAFF_TAKEOVER_PAUSE

# Fixed replies sent without the model: both languages, since we do not know which one the customer reads.
# The Kyrgyz lines should be checked by a native speaker.
# A photo, a video, a file or a voice message the AI could not hear, sent without words: a person looks at it, and the
# AI asks for the request in text, in the words of what this business's customers come for (Pack.promise).
_HELPS_WITH = {"booking": ("жазылууга", "с записью"), "order": ("буйрутма берүүгө", "с заказом"),
               "stay": ("брондоого", "с бронью"), "request": ("өтүнмө калтырууга", "с заявкой")}


def text_only_reply(promise: str) -> str:
    ky, ru = _HELPS_WITH[promise]
    return (f"Азырынча текстти гана окуйм, бул билдирүүнү кызматкерге өткөрдүм. Эмне керек экенин текст менен жазыңыз — "
            f"дароо {ky} жардам берем.\n"
            f"Я пока читаю только текст, а это сообщение передал сотруднику. Напишите текстом, что нужно, — и я сразу "
            f"помогу {ru}.")


TEXT_ONLY_REPLIES = frozenset(text_only_reply(promise) for promise in _HELPS_WITH)
TEXT_ONLY_REPLY = text_only_reply("booking")
# What every business sent before 12 Dec 2026: still in stored chats, still not an answer (joop/pilot.py).
OLD_TEXT_ONLY_REPLY = (
    "Азырынча текст билдирүүлөрдү гана түшүнөм. Сураныч, текст менен жазыңыз.\n"
    "Я пока понимаю только текстовые сообщения. Напишите, пожалуйста, текстом — и я сразу помогу с записью."
)
ERROR_REPLY = (
    "Кечиресиз, азыр жооп бере албай жатам. Администратор жакында жооп берет.\n"
    "Извините, сейчас не получается ответить. Я передал ваше сообщение администратору, с вами свяжутся."
)
# Sent once when the AI stops in a chat that made it answer too often (_answers_spent): a person takes the chat.
HANDED_OVER_REPLY = (
    "Мындан ары сизге администратор жооп берет.\n"
    "Дальше вам ответит администратор."
)
ANSWERS_PER_HOUR = 60  # the AI's answers in one chat: a long booking takes about twenty
ANSWERS_PER_DAY = 200  # one answer every few minutes, to somebody's auto-reply, never makes sixty in an hour
STOP_FIRST, STOP_AGAIN = timedelta(hours=1), timedelta(hours=24)  # the AI's silence after the limit; again within a day
# Start of an answer sent after an outage, when the customer already got ERROR_REPLY (joop/recovery.py).
LATE_PREFIX_RU = "Извините, что отвечаю с задержкой.\n\n"
LATE_PREFIX_KY = "Кечиресиз, кечигип жооп берип жатам.\n\n"
EXTERNAL_DOWN_REPLY = (  # Altegio keeps a clinic's schedule as well as a salon's: «в системе записи», not «салона»
    "Не получилось сразу подтвердить запись в системе записи. Я передала заявку администратору — "
    "он подтвердит время и напишет вам."
)
ASK_CONTACTS_REPLY = (
    "Чтобы записать вас, напишите, пожалуйста, имя и номер телефона, например: Айбек, 0555 123 456."
)
# The same question where nobody is booked for a time: a table, a room, a yurt, a car or a hall is reserved, and a
# request goes to the staff (a taxi, a repair, a tour). A hotel was told «Чтобы записать вас».
ASK_RESERVE_CONTACTS = "Чтобы забронировать, напишите, пожалуйста, имя и номер телефона, например: Айбек, 0555 123 456."
ASK_REQUEST_CONTACTS = "Чтобы передать заявку, напишите, пожалуйста, имя и номер телефона, например: Айбек, 0555 123 456."
DEFAULT_GREETING = (
    "Здравствуйте! Это ИИ-помощник «{name}»: отвечаю сразу, а если нужно — позову администратора. "
    "Напишите, что беспокоит или на какую услугу хотите записаться, — подберу удобное время."
)
# The /start greeting's second sentence in the words of what the sphere gives: a café was asked «что беспокоит»
# and a shop «на какую услугу хотите записаться».
_GREETING_ASK = {
    "place": "Напишите, на какой день и сколько вас будет, — подберу свободное время.",
    "order": "Напишите, что хотите заказать, — подскажу цены и оформлю заказ.",
    "stay": "Напишите даты и сколько вас будет, — подберу свободные варианты.",
    "hall": "Напишите дату и сколько будет гостей, — подберу свободный зал.",
    "car": "Напишите даты, когда нужна машина, — подберу свободную.",
    "request": "Напишите, что нужно, — подскажу цену и передам заявку.",
}


_CARE = ("clinic", "dental", "lab", "vet", "optics")  # where «что беспокоит» is the right question


def default_greeting(pack) -> str:
    """The greeting a business gets until it writes its own: a clinic's stays DEFAULT_GREETING."""
    kind = ("place" if pack.has("booking") and pack.books_places and pack.promise == "booking" else pack.promise)
    if kind == "stay" and pack.stay_kind in ("hall", "car"):
        kind = pack.stay_kind
    if kind == "booking" and pack.name in _CARE:
        return DEFAULT_GREETING
    ask = _GREETING_ASK.get(kind, "Напишите, на какую услугу хотите записаться, — подберу удобное время.")
    return DEFAULT_GREETING.split(" Напишите, ", 1)[0] + " " + ask


@dataclass
class Outcome:
    reply: str | None = None
    admin_notes: list[str] = field(default_factory=list)
    booking_id: int | None = None
    request_id: int | None = None  # booking request without a slot (Lead of kind "request")
    lead_id: int | None = None  # handoff, media or error lead
    order_id: int | None = None
    qualified_lead_id: int | None = None  # Lead of kind "lead"
    stay_id: int | None = None  # hotel nights (joop/stays.py)
    changed_booking_id: int | None = None  # the customer's own booking cancelled or moved (joop/selfservice.py)
    freed_slot_ids: list[int] = field(default_factory=list)  # times given back, offered to the waiting list on delivery
    skipped: str = ""  # why nothing was sent, for logs and tests
    language_fixed: bool = False
    kyrgyz: str = ""  # Message.kyrgyz: how a Kyrgyz message was answered
    confirmation_fixed: bool = False  # the reply claimed a booking that was not made and was rewritten
    usage: dict = field(default_factory=empty_usage)
    cost_usd: float | None = None
    ask_contact: bool = False  # Telegram: put «Отправить мой номер» under the reply (_offer_contact)
    drop_contact: bool = False  # Telegram: the number has come, take that button away


def blocked(session: Session, business_id: int, channel: str, chat_id: str) -> bool:
    """Staff put this chat on the block list (a spammer, an abusive sender): Joop stays silent and spends nothing."""
    return session.exec(select(Conversation.id).where(Conversation.business_id == business_id, Conversation.channel == channel,
                                                      Conversation.chat_id == chat_id, Conversation.blocked_at != None)).first() is not None  # noqa: E711


CHAT_WAIT = 150.0  # seconds a message waits for the one before it in the same chat: a model call with its retries
_turns_guard = threading.Lock()
_turns: dict[tuple[int, str, str], tuple[threading.Lock, int]] = {}  # chats being answered now, with how many wait
_inside = threading.local()  # the chats whose turn this thread has taken, or has waited out


@contextmanager
def chat_turn(business_id: int, channel: str, chat_id: str):
    """One message of a chat at a time, in arrival order. People send two or three messages in a row and Telegram and
    Meta deliver some twice: handled side by side, the second would be answered without the first reply in its
    history (two answers to one question, the same time booked twice) and a repeated delivery would get a second
    answer. Other chats are not held back. One process serves everything (python -m joop serve), so a lock in memory
    is enough. A message that waited CHAT_WAIT goes ahead anyway: late and out of order beats never.

    Asking again inside the turn costs nothing: dispatch holds the turn until the reply is sent and handle_incoming
    asks for it too. That holds after a wait that ran out as well: the message waits CHAT_WAIT once, not twice."""
    key = (business_id, channel, chat_id)
    mine: set = _inside.__dict__.setdefault("chats", set())
    if key in mine:
        yield
        return
    with _turns_guard:
        lock, waiting = _turns.get(key) or (threading.Lock(), 0)
        _turns[key] = (lock, waiting + 1)
    held = lock.acquire(timeout=CHAT_WAIT)
    if not held:
        log.warning("A %s message of business %s waited %.0f s for its chat's turn and goes ahead", channel, business_id, CHAT_WAIT)
    mine.add(key)
    try:
        yield
    finally:
        mine.discard(key)
        if held:
            lock.release()
        with _turns_guard:
            lock, waiting = _turns[key]
            if waiting <= 1:
                del _turns[key]
            else:
                _turns[key] = (lock, waiting - 1)


def handle_incoming(
    session: Session,
    business: Business,
    incoming: IncomingMessage,
    get_llm: Callable[[], LLMClient],
    now_utc: datetime | None = None,
    base_url: str = "",
    get_altegio: Callable[[Business], "altegio.AltegioClient | None"] | None = None,
) -> Outcome:
    """One incoming message: what to answer and whom to tell. The chat's messages take turns (chat_turn), and the
    outcome is committed before the turn passes on, so the next message reads this one's reply."""
    if session.info.get("atomic"):  # one unit that its caller rolls back whole (joop/pitch.py): no turns, no commits
        return _offer_contact(session, business, incoming,
                              _handle_incoming(session, business, incoming, get_llm, now_utc, base_url, get_altegio))
    free(session)  # never wait for a chat's turn while holding the database
    with chat_turn(business.id, incoming.channel, incoming.chat_id):
        outcome = _handle_incoming(session, business, incoming, get_llm, now_utc, base_url, get_altegio)
        _offer_contact(session, business, incoming, outcome)
        session.commit()
        return outcome


_A_PHONE = re.compile(r"\+?\d[\d\s\-()]{7,}\d")


def _offer_contact(session: Session, business: Business, incoming: IncomingMessage, outcome: Outcome) -> Outcome:
    """A reply in the bot's Telegram chat that asks for a phone gets the button «Отправить мой номер»: one tap
    instead of typing, and the number is the account's own, so a returning customer is recognised in a new chat
    (memberships.trusted_phone). A reply that gives a phone («Наш телефон: …») is not a request. The button goes
    away with the reply to a message that brought a number, tapped or typed. Not once the chat's number is known
    for sure, and not in the owner's personal account, where a bot cannot show buttons."""
    if incoming.channel != "telegram" or is_personal(incoming.chat_id) or not outcome.reply:
        return outcome
    if _A_PHONE.search(incoming.text or ""):
        outcome.drop_contact = True
        return outcome
    if "телефон" not in outcome.reply.casefold() or _A_PHONE.search(outcome.reply):
        return outcome
    known = session.exec(select(Conversation.verified_phone).where(
        Conversation.business_id == business.id, Conversation.channel == "telegram",
        Conversation.chat_id == incoming.chat_id)).first()
    outcome.ask_contact = known == ""  # None: no such chat (the owner's commands), nothing to offer
    return outcome


def _handle_incoming(
    session: Session,
    business: Business,
    incoming: IncomingMessage,
    get_llm: Callable[[], LLMClient],
    now_utc: datetime | None = None,
    base_url: str = "",
    get_altegio: Callable[[Business], "altegio.AltegioClient | None"] | None = None,
) -> Outcome:
    now = now_utc or utcnow()
    now_local = utc_to_local(now, business.timezone)
    off = is_off_hours(now_local, business.work_start, business.work_end, business.days_off, business.closed_dates)

    if incoming.external_id and _already_seen(session, business.id, incoming.external_id):
        return Outcome(skipped="duplicate")
    if incoming.kind == "command" and owner_commands.is_admin_chat(business, incoming.channel, incoming.chat_id):
        answer = owner_commands.answer(session, business, incoming.text or "", now)
        if answer is not None:  # the owner's numbers: no conversation, no messages, no model
            return Outcome(reply=answer)

    if incoming.channel == "telegram" and is_personal(incoming.chat_id):
        connection, _ = split_chat_id(incoming.chat_id)
        if not business.telegram_business_connection or connection != business.telegram_business_connection:
            return Outcome(skipped="unknown_connection")  # someone else's account added our bot (joop/tgbusiness.py)

    if blocked(session, business.id, incoming.channel, incoming.chat_id):
        return Outcome(skipped="blocked")  # on the block list: not stored, no model, no note to staff

    if incoming.kind == "command":
        linked = _admin_link(session, business, incoming, now)
        if linked is not None:  # the alerts code is a secret: never stored as a message, never a «customer»
            return linked

    conv = _get_or_create_conversation(session, business, incoming, now)
    if not conv.staff_test and (incoming.staff_test or owner_commands.is_admin_chat(business, incoming.channel, incoming.chat_id)
                                or _is_test_start(business, incoming)):
        conv.staff_test = True  # the owner or staff trying their own bot: answered, but counted nowhere (joop/stats.py)
        session.add(conv)

    if incoming.kind == "echo":
        return _handle_echo(session, business, conv, incoming, now, off)

    if incoming.kind == "command":
        tied = _tie_page_booking(session, business, conv, incoming, now, off)
        if tied is not None:  # a tap on the booking page's link, not a customer's question: no dialogue to count
            return tied

    text = (incoming.text or "").strip()
    stored = (voice.STORED_PREFIX + text) if incoming.transcribed else text
    if incoming.kind == "media":
        stored = f"[{incoming.media_label or 'вложение'}]" + (f" {text}" if text else "")
    said = _add_message(session, business, conv, "customer", stored, now, off, incoming.external_id)
    said.media_ref = incoming.media_ref[:2000]  # staff open the photo, file or voice from the panel (joop/web/media.py)
    said_before = conv.last_customer_at  # «стоп» as the first word after what we sent unasked (broadcasts.opt_change)
    conv.last_customer_at = now
    if incoming.user_name and not conv.display_name:
        conv.display_name = incoming.user_name[:120]
    if incoming.verified_phone and normalize_phone(incoming.verified_phone):
        conv.verified_phone = normalize_phone(incoming.verified_phone) or ""  # the channel vouches for it

    if incoming.kind == "command":
        handled = _handle_command(session, business, conv, incoming, text, now, off, base_url)
        if handled is not None:
            return handled

    # "стоп" after a broadcast: recorded even while staff answer by hand, so nobody gets the next one
    opt = broadcasts.opt_change(session, conv, text, said_before) if incoming.kind in {"text", "command"} else None
    if opt is not None:
        conv.broadcast_opt_out = opt
        session.add(conv)

    if not business.bot_enabled:
        return Outcome(skipped="bot_disabled")
    if not access_ok(session, business.id, now):  # trial over or not paid: staff answer by hand
        # In WhatsApp and Instagram staff see the message in their own app; a Telegram or site chat is read only by
        # the bot, so staff get it as a note, with why the AI is quiet (joop/period_end.py).
        seen_by_bot_only = conv.channel in ("telegram", "web") and not is_personal(conv.chat_id) and not is_test(conv)
        told = [period_end.stopped_note(session, business, conv, stored, now, base_url)] if seen_by_bot_only and stored else []
        return Outcome(skipped="subscription", admin_notes=told)
    if conv.ai_paused_until and conv.ai_paused_until > now:
        # Staff answer this chat themselves. In WhatsApp and Instagram they see the message in their own app;
        # a Telegram or web chat customer is seen only by the bot, so staff get it as a note.
        # A chat in the owner's personal Telegram is already in front of them: no note.
        seen_by_bot_only = conv.channel in ("telegram", "web") and not is_personal(conv.chat_id)
        told = seen_by_bot_only and bool(stored) and not _waits_after_limit(session, conv, now)
        return Outcome(skipped="paused", admin_notes=[_paused_note(conv, stored, base_url)] if told else [])

    spent = None if is_test(conv) else _answers_spent(session, conv, now)
    if spent is not None:  # somebody's auto-reply, a bot, a game: each answer is a paid model call, and it has no end
        return _hand_over(session, business, conv, spent, now, off)

    if opt is not None:
        reply = broadcasts.opt_reply(opt, text)
        _add_message(session, business, conv, "ai", reply, now, off)
        return Outcome(reply=reply)

    paid = deposits.capture(session, business, conv, incoming, text, now)
    if paid is not None:  # a receipt or "оплатила" while a booking waits for prepayment
        _add_message(session, business, conv, "ai", paid.reply, now, off)
        return Outcome(reply=paid.reply, admin_notes=[paid.note])

    if incoming.kind == "text":
        yes = confirm.capture(session, business, conv, text, now)
        if yes is not None:  # "да" to the reminder's question, which was the AI's last word: confirmed, no model call
            _add_message(session, business, conv, "ai", yes.reply, now, off)
            return Outcome(reply=yes.reply)

    if incoming.kind == "media":
        label = incoming.media_label or "вложение"
        if text:  # «сделайте кружку с этим фото к пятнице»: the AI answers the words, a person looks at the photo
            lead = _add_lead(session, business, conv, "media", f"Клиент прислал {label} с подписью. ИИ ответил на подпись, "
                             f"а {label} не видит: посмотрите в диалоге.", now, off)
            outcome = _model_reply(session, business, conv, incoming.channel, text, now, get_llm, base_url, get_altegio,
                                   intake.capture(session, conv, text, now))
            outcome.admin_notes.insert(0, _lead_note(business, conv, lead, off))
            outcome.lead_id = outcome.lead_id or lead.id
            return outcome
        lead = _add_lead(session, business, conv, "media", f"Клиент прислал: {label}. Нужно ответить вручную.", now, off)
        reply = text_only_reply(get_pack(business.niche).promise)
        _add_message(session, business, conv, "ai", reply, now, off)
        return Outcome(reply=reply, admin_notes=[_lead_note(business, conv, lead, off)], lead_id=lead.id)

    if not text:
        return Outcome(skipped="empty")

    added = upsell.capture(session, conv, text, now)
    if added is not None:  # "да" right after "Хотите добавить …?"
        _add_message(session, business, conv, "ai", added[0], now, off)
        return Outcome(reply=added[0], admin_notes=[added[1]] if added[1] else [])

    rated = capture_rating(session, business, conv, text, now, off)
    if rated is not None:  # "5" right after "оцените визит от 1 до 5"
        _add_message(session, business, conv, "ai", rated.reply, now, off)
        return Outcome(reply=rated.reply, admin_notes=[rated.admin_note] if rated.admin_note else [], lead_id=rated.lead_id)

    answered = intake.capture(session, conv, text, now)
    return _model_reply(session, business, conv, incoming.channel, text, now, get_llm, base_url, get_altegio, answered)


def _model_reply(
    session: Session,
    business: Business,
    conv: Conversation,
    channel: str,
    text: str,
    now: datetime,
    get_llm: Callable[[], LLMClient],
    base_url: str = "",
    get_altegio: Callable[[Business], "altegio.AltegioClient | None"] | None = None,
    answered=None,
    late: bool = False,
) -> Outcome:
    """The model's reply to the conversation's last customer message, checked by code and stored.

    ``late``: an answer after an outage (joop/recovery.py). A failed model call then raises instead of
    storing the fallback reply and another request, and the stored reply starts with an apology."""
    now_local = utc_to_local(now, business.timezone)
    off = is_off_hours(now_local, business.work_start, business.work_end, business.days_off, business.closed_dates)
    hidden = samples.hidden_from_customers(session, business, channel)  # the sign-up example is not for customers
    services = [r for r in session.exec(select(Service).where(Service.business_id == business.id).order_by(Service.sort, Service.id)).all()
                if r.id not in hidden.services]
    on_sale = [r for r in services if r.available and not r.sold_out]  # area and route hints price these, whatever the prompt shows
    services, catalog_hint = _catalog_for_prompt(session, conv, services, text)
    staff = [r for r in session.exec(select(Staff).where(Staff.business_id == business.id).order_by(Staff.id)).all()
             if r.id not in hidden.staff]
    faqs = [r for r in session.exec(select(Faq).where(Faq.business_id == business.id).order_by(Faq.id)).all() if r.id not in hidden.faq]
    slots = free_slots(session, business.id, now_local, exclude_staff=hidden.staff,  # before the limit, not after
                       lead_minutes=lead_for(business))
    own = selfservice.own_bookings(session, business, conv, now_local)  # the panel's test chat too: the owner tries it
    system = build_system_prompt(
        business=business,
        hide_hours=hidden.hours,
        hide_contacts=hidden.contacts,
        hide_terms=hidden.terms,
        own_bookings=own,
        services=services,
        staff=staff,
        faqs=faqs,
        slots=slots,
        now_local=now_local,
        conversation=conv,
        channel=channel,
        catalog_hint=catalog_hint,
        extra_facts=(intake.ANSWERED_HINT if answered else "")
        + ("\n".join(stays.prompt_lines(session, business, now_local.date(), hidden.staff) + [stays.rule(business)])
           if pack_has(business, "stay") else "")
        + _requested_slot_hint(session, conv, slots, now_local, now, business)
        + placement.prompt_hint(session, business, conv, base_url)
        + regulars.prompt_hint(session, business, conv, now_local)
        + (memberships.prompt_hint(session, business, conv, now_local) if pack_offers(business, "memberships") else "")
        + (jobs.prompt_hint(session, business, conv, now, text) if pack_offers(business, "jobs") else "")
        + (order_status.prompt_hint(session, business, conv, now) if pack_has(business, "order") else "")
        + (area_price.prompt_hint(session, conv, on_sale, text) if pack_offers(business, "area_price") else "")
        + (repeat_order.prompt_hint(session, business, conv, now) if pack_offers(business, "repeat_order") else "")
        + (routes.prompt_hint(session, conv, on_sale, text, routes.WORDS[get_pack(business.niche).route_words])
           if pack_offers(business, "route_price") else ""),
    )
    history = _history(session, conv, now)
    free(session)  # the customer's message is kept, and nobody waits for the database while the model thinks

    try:
        llm = get_llm()
        pack = get_pack(business.niche)
        result: AgentReply = llm.respond(system, history, schema=response_schema(pack.outcomes, change=bool(own)))
        health.record_success(now)
    except Exception as exc:
        log.exception("Model call failed for business %s", business.slug)
        health.record_failure(exc, now, late=late)  # the reason for the founder; the business sees only the lead
        if late:
            raise
        lead = _add_lead(session, business, conv, "error", f"ИИ не смог ответить на сообщение: «{text[:300]}»", now, off)
        _add_message(session, business, conv, "ai", ERROR_REPLY, now, off)
        return Outcome(reply=ERROR_REPLY, admin_notes=_outage_notes(session, business, conv, lead, now, off), lead_id=lead.id)

    outcome = Outcome(reply=result.reply, usage=dict(result.usage))
    # The model may only use outcomes the niche enables; anything else is ignored.
    if result.booking and not (pack.has("booking") or pack.has("request")):
        result.booking = None
    if result.booking and result.booking.get("slot_id") is not None and not pack.has("booking"):
        result.booking["slot_id"] = None
    ordered: Order | None = None
    stayed: Stay | None = None
    rx_note = ""
    if result.order and pack.has("order"):
        outcome.reply, order, rx_note = _try_order(session, business, pack, conv, result.order, result.reply, now, off,
                                                   channel, hidden.services, hidden.terms)
        if order is not None:
            ordered = order
            outcome.order_id = order.id
            outcome.admin_notes.append(_order_note(session, conv, order, off))
            outcome.admin_notes.extend(stock.take_for_order(session, order.id, now))
    if result.lead and pack.has("lead"):
        outcome.reply, qualified = _qualified_lead(session, business, pack, conv, result.lead, outcome.reply, now, off)
        if qualified is not None:
            outcome.qualified_lead_id = qualified.id
            outcome.admin_notes.append(_lead_note(business, conv, qualified, off))
    if result.stay and pack.has("stay"):
        name = (result.stay.get("name") or "").strip()[:120]
        phone = normalize_phone(result.stay.get("phone"))
        if not name or not phone or not _name_given(session, conv, name):
            outcome.reply = ASK_RESERVE_CONTACTS
        else:
            done = stays.book(session, business, conv, result.stay, outcome.reply, now_local.date(), now, off,
                              channel, name, phone, hidden.staff)
            outcome.reply = done.reply
            if done.stay is not None:
                stayed = done.stay
                outcome.stay_id = done.stay.id
                conv.customer_name, conv.customer_phone = name, phone
                session.add(conv)
                outcome.admin_notes.append(_stay_note(done.stay, off, stays.by_day(business), stays.words(business)))
    if result.change and own:  # the customer's own booking: cancelled or moved here, not by staff
        done = selfservice.apply(session, business, conv, result.change, now_local, is_kyrgyz_message(text), hidden.staff)
        outcome.reply = done.reply
        result.booking, result.handoff = None, None  # one answer to one request
        if done.changed is not None:
            outcome.changed_booking_id = done.changed.id
            outcome.admin_notes.append(done.note)
        if done.freed is not None:
            outcome.freed_slot_ids.append(done.freed.id)
        if done.handoff:
            lead = _add_lead(session, business, conv, "handoff", done.handoff, now, off)
            outcome.lead_id = lead.id
            outcome.admin_notes.append(_lead_note(business, conv, lead, off))
    booked: Booking | None = None
    if result.booking:
        if result.booking.get("slot_id") is None:
            outcome.reply, request = _booking_request(session, business, conv, result.booking, outcome.reply, now, off)
            if request is not None:
                outcome.request_id = request.id
                if waitlist.add_entry(session, business, conv, request, result.booking, now, text) is not None:
                    outcome.reply += waitlist.waiting_line(is_kyrgyz_message(text))
                outcome.admin_notes.append(_request_note(conv, request, off, pack))
        else:
            # A test chat books in Joop only: a test must not put a record into the salon's real journal.
            client = (get_altegio(business) if get_altegio and business.altegio_location_id and not is_test(conv)
                      else None)
            try:
                outcome.reply, booking = _try_booking(
                    session, business, conv, result.booking, outcome.reply, now, now_local, off, channel, pack, client,
                    hidden.staff,
                )
            except _ExternalDown as down:  # the salon's own booking system did not answer: staff confirm the time
                data = dict(result.booking, preferred_time=down.when)
                _, request = _booking_request(session, business, conv, data, "", now, off)
                booking = None
                outcome.reply = EXTERNAL_DOWN_REPLY
                if request is not None:
                    outcome.request_id = request.id
                    outcome.admin_notes.append(_request_note(conv, request, off, pack))
            if booking is not None:
                outcome.booking_id = booking.id
                waitlist.mark_booked(session, conv.id)
                booked = booking
                deposits.require(business, booking, now)
                outcome.admin_notes.append(_booking_note(business, booking, off))
    if answered is not None:
        outcome.admin_notes.append(intake.answers_note(answered))
    if result.handoff:
        lead = _add_lead(session, business, conv, "handoff", result.handoff, now, off)
        outcome.lead_id = lead.id
        outcome.admin_notes.append(_lead_note(business, conv, lead, off))

    # Confirmation guard: the model sometimes says "вы записаны" / "кабыл алдым" while it is still asking
    # for a phone number or a time. Nothing was captured, so rewrite the reply once without the claim.
    captured = any(x is not None for x in (outcome.booking_id, outcome.request_id, outcome.order_id, outcome.qualified_lead_id,
                                           outcome.stay_id, outcome.changed_booking_id))
    if outcome.reply and not captured and claims_confirmation(outcome.reply) and not _has_capture(session, conv):
        free(session)
        fixed = llm.remove_false_confirmation(outcome.reply, outcome.usage)
        if fixed and not adds_no_numbers(outcome.reply, fixed):  # the model's edit changed a time or a sum: cut by code
            fixed = ""
        if not fixed or claims_confirmation(fixed):
            fixed = drop_claim_sentences(fixed or "") or drop_claim_sentences(outcome.reply)
        if fixed and not claims_confirmation(fixed):
            outcome.reply = fixed
            outcome.confirmation_fixed = True

    # Language guard: a Kyrgyz message sometimes gets a Russian answer because the business data
    # is in Russian. Rewrite such a reply once; keep the draft if the rewrite is not Kyrgyz either, or if it changed
    # a number: a wrong time or sum in Kyrgyz is worse than the right one in Russian.
    if is_kyrgyz_message(text):
        # also when the model wrote nothing: the code's own confirmation follows in Kyrgyz (counted for the founder)
        outcome.kyrgyz = "ky"
        if outcome.reply and not looks_kyrgyz(outcome.reply):
            free(session)  # the booking or order is decided: the rewrite only changes words
            rewritten = llm.rewrite_in_kyrgyz(outcome.reply, outcome.usage)
            if rewritten and looks_kyrgyz(rewritten) and same_numbers(outcome.reply, rewritten):
                outcome.reply = rewritten
                outcome.language_fixed = True
            else:  # counted for the founder: where Kyrgyz customers still read Russian, and why
                outcome.kyrgyz = "numbers" if rewritten and looks_kyrgyz(rewritten) else "untranslated"
    # Cheap fixes without a model call: Latin look-alike letters inside Cyrillic words, and Russian
    # service names left in a Kyrgyz reply.
    if outcome.reply:
        outcome.reply = fix_mixed_script(outcome.reply)
        if is_kyrgyz_message(text) and looks_kyrgyz(outcome.reply):
            outcome.reply = use_kyrgyz_names(outcome.reply, {sv.name: sv.name_ky for sv in services if sv.name_ky})

    # The saved action's facts, written by the code (joop/confirmations.py): after the guards, so a rewrite cannot
    # change them, and before the introduction and the extra lines, so a removed sentence never takes those along.
    recent = session.exec(select(Message.text).where(Message.conversation_id == conv.id, Message.role == "customer")
                          .order_by(Message.id.desc()).limit(5)).all()
    # The reply's own language (a rewrite that failed leaves it Russian: no Kyrgyz line under a Russian body);
    # with no reply, the chat's — «Айбек 0555…» alone says nothing.
    ky = looks_kyrgyz(outcome.reply) if outcome.reply.strip() else chat_is_kyrgyz([text, *recent])
    if booked is not None:
        outcome.reply = confirmations.with_booking(outcome.reply, booked, ky, now_local.date(), get_pack(business.niche).books_places)
    if ordered is not None:
        rows = list(session.exec(select(OrderLine).where(OrderLine.order_id == ordered.id).order_by(OrderLine.id)).all())
        names_ky = {sv.id: sv.name_ky for sv in services if sv.name_ky} if ky else {}
        facts = confirmations.order_facts(rows, ordered.total, ordered.delivery_fee,
                                          samples.order_terms(business, hidden.terms), names_ky)
        outcome.reply = confirmations.with_order(outcome.reply, facts, ky) + (f"\n{rx_note}" if rx_note else "")
    if stayed is not None:
        hall = stays.by_day(business)
        outcome.reply = confirmations.with_stay(outcome.reply, stayed, hall, hall or "{guests}" in stays.words(business).confirm,
                                                ky, stays.confirmation(business, stayed))

    first_contact = bool(outcome.reply) and trust.first_contact(session, conv)
    if outcome.reply and channel in trust.INTRO_CHANNELS and first_contact:
        outcome.reply = trust.with_intro(business, outcome.reply, is_kyrgyz_message(text))

    if booked is not None and outcome.reply:  # added after the guards so they cannot reword them
        kyrgyz = ky
        loyalty = intake.loyalty_line(session, business, booked, kyrgyz)
        outcome.reply += loyalty + intake.after_booking(business, booked, kyrgyz) + deposits.reply_line(business, booked, now, kyrgyz)
        outcome.reply += upsell.offer(session, business, booked, kyrgyz)
        if loyalty:
            outcome.admin_notes.append(f"Бонус: у {booked.customer_name} {booked.loyalty_visit}-й визит "
                                       f"({fmt_slot(booked.start)}) — {business.loyalty_reward.strip()}")
        session.add(booked)

    if outcome.reply and pack.has("order") and not outcome.order_id:  # «напишем, когда появится» (joop/restock.py)
        outcome.reply += restock.watch_line(session, business, conv, text, now, is_kyrgyz_message(text), hidden.services)

    # The free plan pays with one line: Joop's name on the first reply and on every booking (free_plan.py)
    if outcome.reply and channel in free_plan.CHANNELS and (booked is not None or first_contact) \
            and free_plan.is_free(get_subscription(session, business.id)):
        outcome.reply = free_plan.with_signature(outcome.reply, base_url, is_kyrgyz_message(text), business.slug)

    outcome.cost_usd = cost_usd(outcome.usage, getattr(llm, "model", ""))
    if outcome.reply and late:
        outcome.reply = (LATE_PREFIX_KY if is_kyrgyz_message(text) else LATE_PREFIX_RU) + outcome.reply
    if outcome.reply:
        msg = _add_message(session, business, conv, "ai", outcome.reply, now, off)
        msg.input_tokens = outcome.usage.get("input_tokens", 0) + outcome.usage.get("cache_read_input_tokens", 0)
        msg.output_tokens = outcome.usage.get("output_tokens", 0)
        msg.cost_usd = outcome.cost_usd or 0.0
        msg.language_fixed = outcome.language_fixed
        msg.kyrgyz = outcome.kyrgyz
    return outcome


# --- helpers -----------------------------------------------------------------------------------


def _has_capture(session: Session, conv: Conversation) -> bool:
    """Did this conversation already produce a booking, request, lead or order (so "вы записаны" may be true)?"""
    if session.exec(select(Booking.id).where(Booking.conversation_id == conv.id, Booking.status == "booked")).first():
        return True
    if session.exec(select(Order.id).where(Order.conversation_id == conv.id)).first():
        return True
    if session.exec(select(Stay.id).where(Stay.conversation_id == conv.id, Stay.status == "booked")).first():
        return True
    return session.exec(select(Lead.id).where(Lead.conversation_id == conv.id, Lead.kind.in_(["request", "lead"]))).first() is not None


def _catalog_for_prompt(session: Session, conv: Conversation, services: list[Service], text: str) -> tuple[list[Service], str]:
    """Large catalogs: send only items relevant to the last customer messages, plus the category list."""
    available = [s for s in services if s.available]
    if len(available) <= CATALOG_PROMPT_LIMIT:
        return services, ""
    recent = session.exec(
        select(Message.text).where(Message.conversation_id == conv.id, Message.role == "customer").order_by(Message.id.desc()).limit(3)
    ).all()
    chosen = select_relevant(available, [text, *recent])
    categories = sorted({s.category for s in available if s.category})
    hint = (
        f"Показаны {len(chosen)} из {len(available)} позиций, подходящих к вопросу клиента."
        + (" Категории: " + ", ".join(categories) + "." if categories else "")
        + " Если нужной позиции нет в показанных, уточни у клиента название или категорию; не говори, что её нет."
    )
    return chosen, hint


def _already_seen(session: Session, business_id: int, external_id: str) -> bool:
    found = session.exec(
        select(Message.id).where(Message.business_id == business_id, Message.external_id == external_id)
    ).first()
    return found is not None


def _get_or_create_conversation(session: Session, business: Business, incoming: IncomingMessage, now: datetime) -> Conversation:
    conv = session.exec(
        select(Conversation).where(
            Conversation.business_id == business.id,
            Conversation.channel == incoming.channel,
            Conversation.chat_id == incoming.chat_id,
        )
    ).first()
    if conv is None:
        conv = Conversation(
            business_id=business.id,
            channel=incoming.channel,
            chat_id=incoming.chat_id,
            display_name=(incoming.user_name or "")[:120],
            created_at=now,
            last_message_at=now,
        )
        session.add(conv)
        session.flush()
    return conv


def _add_message(
    session: Session,
    business: Business,
    conv: Conversation,
    role: str,
    text: str,
    now: datetime,
    off: bool,
    external_id: str = "",
) -> Message:
    msg = Message(
        business_id=business.id,
        conversation_id=conv.id,
        role=role,
        text=text,
        created_at=now,
        off_hours=off,
        external_id=external_id or "",
    )
    session.add(msg)
    conv.last_message_at = now
    session.add(conv)
    return msg


def _add_lead(session: Session, business: Business, conv: Conversation, kind: str, summary: str, now: datetime, off: bool) -> Lead:
    lead = Lead(
        business_id=business.id,
        conversation_id=conv.id,
        kind=kind,
        summary=summary[:1000],
        customer_name=conv.customer_name or conv.display_name,
        customer_phone=conv.customer_phone,
        channel=conv.channel,
        chat_id=conv.chat_id,
        created_at=now,
        off_hours=off,
    )
    session.add(lead)
    session.flush()
    return lead


def _history(session: Session, conv: Conversation, now: datetime) -> list[dict]:
    rows = session.exec(
        select(Message)
        .where(Message.conversation_id == conv.id, Message.created_at >= now - HISTORY_WINDOW)
        .order_by(Message.id.desc())
        .limit(HISTORY_LIMIT)
    ).all()
    # The fallback replies of an outage are not answers: leave them out, so the customer's messages read as one turn.
    return build_history([m for m in reversed(rows) if not (m.role == "ai" and m.text == ERROR_REPLY)])


def _norm(text: str) -> str:
    return " ".join((text or "").split()).casefold()


def _is_own_text(echo: str, sent: list[str]) -> bool:
    """Does an echo match one of our replies? Channels may cut long texts, so a long echo may be a prefix."""
    e = _norm(echo).rstrip("…").strip()
    if not e:
        return False
    for t in sent:
        t = _norm(t)
        if e == t or (len(e) >= 20 and t.startswith(e)):
            return True
    return False


def _last_limit_stop(session: Session, conv: Conversation, now: datetime) -> datetime | None:
    return session.exec(select(Lead.created_at).where(
        Lead.conversation_id == conv.id, Lead.kind == "limit", Lead.created_at > now - STOP_AGAIN).order_by(Lead.id.desc())).first()


def _answers_spent(session: Session, conv: Conversation, now: datetime) -> tuple[int, bool, bool] | None:
    """The AI has answered this chat too often: (how many times, by the day's limit, stopped before in this day).

    Counted from the last stop, not from an hour or a day ago: staff who looked and turned the AI back on have
    decided that this is a customer, and the AI answers them again at once."""
    stopped_at = _last_limit_stop(session, conv, now)
    since = max(now - timedelta(hours=24), stopped_at) if stopped_at else now - timedelta(hours=24)
    times = session.exec(select(Message.created_at).where(
        Message.conversation_id == conv.id, Message.role == "ai", Message.created_at > since)).all()
    in_hour = sum(1 for at in times if at > now - timedelta(hours=1))
    if in_hour >= ANSWERS_PER_HOUR:
        return in_hour, False, stopped_at is not None
    if len(times) >= ANSWERS_PER_DAY:
        return len(times), True, stopped_at is not None
    return None


def _hand_over(session: Session, business: Business, conv: Conversation, spent: tuple[int, bool, bool], now: datetime,
               off: bool) -> Outcome:
    """Stop answering this chat: one line to the customer, one request to staff, then silence until the pause ends."""
    answers, by_day, again = spent
    pause = STOP_AGAIN if by_day or again else STOP_FIRST
    conv.ai_paused_until = now + pause
    session.add(conv)
    summary = (
        f"ИИ остановлен в этом чате на {'сутки' if pause == STOP_AGAIN else 'час'}: "
        f"{'за последние сутки' if by_day else 'за последний час'} он ответил {answers} {plural(answers, 'раз', 'раза', 'раз')}. "
        "Так бывает, когда с ИИ переписывается чужой бот или автоответчик, либо кто-то пишет ради забавы. "
        "Клиенту сказано, что дальше ответит администратор. Если это клиент — ответьте ему или снова включите ИИ в диалоге. "
        "Если бот или спам — добавьте чат в чёрный список.")
    lead = _add_lead(session, business, conv, "limit", summary, now, off)
    # ...and the same words in the dialogue itself, where staff ask «почему ИИ молчит?»
    session.add(ConversationNote(business_id=business.id, conversation_id=conv.id, author="Joop AI", text=summary, created_at=now))
    _add_message(session, business, conv, "ai", HANDED_OVER_REPLY, now, off)
    return Outcome(reply=HANDED_OVER_REPLY, admin_notes=[_lead_note(business, conv, lead, off)], lead_id=lead.id)


def _waits_after_limit(session: Session, conv: Conversation, now: datetime) -> bool:
    """The limit stopped this chat and nobody from staff has written in it since. They were told once, by the request;
    a note for every further message of a bot would bury their alerts chat."""
    stopped_at = _last_limit_stop(session, conv, now)
    return stopped_at is not None and session.exec(select(Message.id).where(
        Message.conversation_id == conv.id, Message.role == "staff", Message.created_at >= stopped_at)).first() is None


def _paused_note(conv: Conversation, text: str, base_url: str) -> str:
    who = conv.customer_name or conv.display_name or "Клиент"
    where = {"telegram": "Telegram", "web": "чат на сайте"}.get(conv.channel, conv.channel)
    link = f"{base_url.rstrip('/')}/panel/conversations/{conv.id}" if base_url else "панель → «Диалоги»"
    body = text if len(text) <= 300 else text[:299] + "…"
    return f"{who} пишет в диалог, где отвечаете вы ({where}): «{body}»\nОтветить: {link}"


def _handle_echo(
    session: Session, business: Business, conv: Conversation, incoming: IncomingMessage, now: datetime, off: bool
) -> Outcome:
    """A message the business sent from its own app. Ours -> ignore; typed by staff -> pause the AI."""
    text = (incoming.text or "").strip()
    recent_ai = session.exec(
        select(Message.text)
        .where(Message.conversation_id == conv.id, Message.role == "ai")
        .order_by(Message.id.desc())
        .limit(5)
    ).all()
    if _is_own_text(text, list(recent_ai)):
        return Outcome(skipped="own_echo")
    _add_message(session, business, conv, "staff", text or "[сообщение администратора]", now, off, incoming.external_id)
    conv.ai_paused_until = max(conv.ai_paused_until or now, now + takeover_pause(business))  # a longer manual pause stays
    session.add(conv)
    return Outcome(skipped="staff_reply")


def greeting_text(business: Business) -> str:
    """The /start greeting with the company's name in place of «{name}». Only that one placeholder: an owner's text
    with other braces («Пишите {имя} и телефон», «скидка {до 20%}») broke `str.format` and /start answered nothing."""
    return (business.greeting or default_greeting(get_pack(business.niche))).replace("{name}", business.name)


def _handle_command(
    session: Session, business: Business, conv: Conversation, incoming: IncomingMessage, text: str, now: datetime, off: bool,
    base_url: str = "",
) -> Outcome | None:
    command, _, argument = text.partition(" ")
    command = command.split("@", 1)[0].lower()
    if command == "/start":
        reply = greeting_text(business)
        if free_plan.is_free(get_subscription(session, business.id)):  # on Telegram this greeting is the first contact
            reply = free_plan.with_signature(reply, base_url, False, business.slug)
        _add_message(session, business, conv, "ai", reply, now, off)
        return Outcome(reply=reply)
    return None  # other slash-texts are answered like normal messages


def _tie_page_booking(session: Session, business: Business, conv: Conversation, incoming: IncomingMessage,
                      now: datetime, off: bool) -> Outcome | None:
    """/start b<id>_<sig> from the booking page's «Напомнить в Telegram» (joop/page_booking.py): this chat gets the
    reminder. Only the answer is stored, so the tap is not counted as a dialogue with the AI (joop/stats.py)."""
    command, _, argument = (incoming.text or "").strip().partition(" ")
    if command.split("@", 1)[0].lower() != "/start" or not argument.strip().startswith(page_booking.REMIND_START):
        return None
    argument, kyrgyz = argument.strip(), argument.strip().endswith(page_booking.KY_MARK)
    taken = page_booking.take_reminder(session, business, argument.removesuffix(page_booking.KY_MARK) if kyrgyz else argument,
                                       incoming.channel, incoming.chat_id, conv.id,
                                       utc_to_local(now, business.timezone).replace(tzinfo=None))
    if taken is None:
        return None
    if taken.customer_name and not conv.display_name:
        conv.display_name = taken.customer_name[:120]
    place = get_pack(business.niche).books_places  # a table or a room is a «бронь», as the page said
    if kyrgyz:  # проверить носителем
        reply = (f"Даяр: бир күн мурун ушул жерге эскертебиз. «{business.name}» {'брондооңуз' if place else 'жазылууңуз'}: "
                 f"{confirm.fmt_slot_ky(taken.start)}"
                 + (f", {taken.staff_name}" if taken.staff_name else "") + ". Суроолорду ушул жерден берсеңиз болот.")
    else:
        reply = (f"Готово: напомним сюда накануне. Ваша {'бронь' if place else 'запись'} в «{business.name}»: {fmt_slot(taken.start)}"
                 + (f", {taken.staff_name}" if taken.staff_name else "") + ". Вопросы можно задать здесь же.")
    _add_message(session, business, conv, "ai", reply, now, off)
    return Outcome(reply=reply)


TEST_START = "test_"  # t.me/<bot>?start=test_<Business.test_link_code>, the panel's «Написать боту» link


def _is_test_start(business: Business, incoming: IncomingMessage) -> bool:
    """The owner's own chat from the panel link. The code is secret, so a customer cannot mark their own chat a test."""
    command, _, argument = (incoming.text or "").strip().partition(" ")
    argument = argument.strip()
    return (incoming.kind == "command" and command.split("@", 1)[0].lower() == "/start" and bool(business.test_link_code)
            and argument.startswith(TEST_START)
            and hmac.compare_digest(argument[len(TEST_START):].encode(), business.test_link_code.encode()))


ADMIN_TRIES_PER_DAY = 10  # wrong alerts codes a business accepts per day, from all chats together
_admin_misses: dict[tuple[int, str], int] = {}


def _admin_link(session: Session, business: Business, incoming: IncomingMessage, now: datetime) -> Outcome | None:
    """/admin <code>, or /start admin_<code> from the panel's one-tap link: this Telegram chat starts getting the alerts.

    Handled before a conversation exists, so the code is never kept in the dialogue history staff can read, and the
    owner's own tap is not counted as a customer. A used code is replaced at once; wrong codes are capped per day.
    """
    command, _, argument = (incoming.text or "").strip().partition(" ")
    command, argument = command.split("@", 1)[0].lower(), argument.strip()
    if command == "/start" and argument.startswith("admin_"):
        argument = argument[len("admin_"):]
    elif command != "/admin":
        return None
    day = (business.id, now.date().isoformat())
    if _admin_misses.get(day, 0) >= ADMIN_TRIES_PER_DAY:
        return Outcome(reply="Слишком много попыток. Попробуйте завтра или возьмите новый код в панели.")
    if incoming.channel == "telegram" and argument and business.admin_link_code and hmac.compare_digest(argument, business.admin_link_code):
        ids = [x for x in business.admin_chat_ids.split(",") if x.strip()]
        current = bot_id(business.telegram_bot_token)
        if business.admin_bot and business.admin_bot != current:
            ids = []  # linked through the previous bot: this one cannot write to them, so they are linked again
        if incoming.chat_id not in ids:
            ids.append(incoming.chat_id)
        business.admin_chat_ids, business.admin_bot = ",".join(ids), current
        business.admin_link_code = new_link_code()  # a code that worked once cannot be reused by whoever saw it
        session.add(business)
        earlier = session.exec(select(Conversation).where(  # the owner tried the bot before linking: that was a test too
            Conversation.business_id == business.id, Conversation.channel == incoming.channel,
            Conversation.chat_id == incoming.chat_id)).first()
        if earlier is not None and not earlier.staff_test:
            earlier.staff_test = True
            session.add(earlier)
        # «о новых заказах и заявках» for a shop, «о новых бронях и заявках» for a hotel: what this business gets
        return Outcome(reply="Готово. Сюда будут приходить уведомления о новых "
                             f"{joined(get_pack(business.niche).results('prep', leads=True))}.")
    if len(_admin_misses) > 10000:
        _admin_misses.clear()
    _admin_misses[day] = _admin_misses.get(day, 0) + 1
    return Outcome(reply="Код не подошёл. Код есть в панели управления: «Настройки» → «Уведомления в Telegram».")


def pack_offers(business: Business, feature: str) -> bool:
    return get_pack(business.niche).offers(feature)


def pack_has(business: Business, outcome: str) -> bool:
    return get_pack(business.niche).has(outcome)


def _stay_note(stay: Stay, off: bool, day: bool = False, words: stays.Words = stays.HOTEL_WORDS) -> str:
    when = " (в нерабочее время)" if off else ""
    if day:  # a banquet hall: one date
        return "\n".join([
            f"Новая бронь зала через ИИ{when}",
            f"{stay.customer_name}, {stay.customer_phone}",
            f"{stay.room_name}: {stay.check_in:%d.%m.%Y}, гостей: {stay.guests}",
            "Бронь предварительная: свяжитесь с клиентом насчёт предоплаты и меню.",
        ])
    guests = "" if words is stays.CAR_WORDS else f", гостей: {stay.guests}"
    return "\n".join([
        f"{words.note_title}{when}",
        f"{stay.customer_name}, {stay.customer_phone}",
        f"{stay.room_name}: {stay.check_in:%d.%m} – {stay.check_out:%d.%m}{guests}",
        words.note_tail,
    ])


def _requested_slot_hint(
    session: Session, conv: Conversation, slots: list[tuple[Slot, Staff]], now_local: datetime, now: datetime,
    business: Business | None = None,
) -> str:
    """Point the model at the slot the customer already named ("завтра в 18:00"), so it books it instead of
    asking "подтверждаете?" again or offering other times."""
    if not slots:
        return ""
    texts = session.exec(
        select(Message.text)
        .where(Message.conversation_id == conv.id, Message.role == "customer", Message.created_at >= now - HISTORY_WINDOW)
        .order_by(Message.id.desc())
        .limit(4)
    ).all()
    wanted = next((t for t in (requested_time(x, now_local.date()) for x in texts) if t), None)
    if wanted is None:
        return ""
    if business is not None and wanted.date() in parse_closed_dates(business.closed_dates):
        return (f"\nКлиент назвал время {fmt_slot(wanted)}, но это нерабочий день компании: не записывай и не принимай "
                "заявку, скажи, что компания в этот день не работает, и предложи ближайший рабочий день.")
    matches = [(slot, m) for slot, m in slots if slot.start == wanted]
    if not matches:
        return (f"\nКлиент назвал время {fmt_slot(wanted)}, но такого свободного окна нет: предложи ближайшие окна из "
                "списка или прими заявку на это время.")
    options = "; ".join(f"окно {slot.id} — {m.name}" for slot, m in matches[:4])
    return (f"\nКлиент сам назвал время {fmt_slot(wanted)}, и оно свободно ({options}). Это и есть выбор клиента: "
            "не переспрашивай «подтверждаете?» и не предлагай другое время. Как только есть имя и телефон, "
            "сразу заполни booking с этим slot_id.")


def _alternatives(
    session: Session, business: Business, now_local: datetime, staff_id: int | None, min_capacity: int = 0,
    min_seats: int = 1, hidden_staff: frozenset[int] = frozenset(), on_day: date | None = None,
) -> list[str]:
    """`on_day`: the day the customer named. This person's free times of that day come first, when there are any."""
    lead = lead_for(business)
    rows: list = []
    if staff_id and staff_id not in hidden_staff:
        if on_day:
            rows = free_slots(session, business.id, now_local, staff_id=staff_id, limit=50, lead_minutes=lead, on_day=on_day)
        rows = rows or free_slots(session, business.id, now_local, staff_id=staff_id, limit=50, lead_minutes=lead)
    rows = [(slot, m) for slot, m in rows if seats_left(slot) >= min_seats][:3]
    if not rows:
        rows = [(slot, m) for slot, m in free_slots(session, business.id, now_local, limit=200, exclude_staff=hidden_staff,
                                                    lead_minutes=lead)
                if seats_left(slot) >= min_seats]
    if min_capacity:
        rows = [(slot, m) for slot, m in rows if not m.capacity or m.capacity >= min_capacity]
    return [f"{fmt_slot(slot.start)} ({member.name})" for slot, member in rows[:3]]


class _ExternalDown(Exception):
    def __init__(self, when: str) -> None:
        super().__init__(when)
        self.when = when


def _try_booking(
    session: Session,
    business: Business,
    conv: Conversation,
    data: dict,
    reply: str,
    now: datetime,
    now_local: datetime,
    off: bool,
    channel: str,
    pack: Pack | None = None,
    external: "altegio.AltegioClient | None" = None,
    hidden_staff: frozenset[int] = frozenset(),
) -> tuple[str, Booking | None]:
    name = (data.get("name") or "").strip()[:120]
    phone = normalize_phone(data.get("phone"))
    if not name or not phone or not _name_given(session, conv, name):
        return (ASK_RESERVE_CONTACTS if pack is not None and pack.books_places else ASK_CONTACTS_REPLY), None

    slot_id = data.get("slot_id")
    slot = session.get(Slot, slot_id) if slot_id else None
    named_day: date | None = None  # set when the time the reply names cannot be booked
    if slot is not None and slot.business_id == business.id:
        wanted = _time_the_number_missed(session, business, conv, reply, slot.start, now)
        if wanted is not None:
            # The model takes a time by its number from a list of up to 200 lines and sometimes copies a neighbour's:
            # «на четверг в 15:00» was saved as Wednesday 15:00 while the reply said Thursday (demo server, 19.12.2026).
            # The customer named the time and the reply repeats it, so that time is booked, with the person the model
            # chose, or nothing is. It is taken from the list the model is offered: not a closed day, not too soon.
            offered = free_slots(session, business.id, now_local, staff_id=slot.staff_id, exclude_staff=hidden_staff,
                                 lead_minutes=lead_for(business), on_day=wanted.date())
            named = next((s for s, _ in offered if s.start == wanted), None)
            log.warning("%s: the model chose %s for a customer who named %s: %s", business.slug, fmt_slot(slot.start),
                        fmt_slot(wanted), "the named time is booked" if named else "nothing is booked")
            if named is not None:
                slot = named
            else:
                named_day = wanted.date()  # the «уже занято» answer below, with this person's free times of that day
    member = session.get(Staff, slot.staff_id) if slot else None
    usable = (
        slot is not None
        and named_day is None
        and slot.business_id == business.id
        and slot.status == "free"
        and slot.start > now_local
        and member is not None
        and member.active
        and member.id not in hidden_staff  # a person from the sign-up example: nobody to come to
    )
    party = int(data.get("party_size") or 0)
    if usable and pack is not None and pack.party_size:
        if party <= 0:
            return "Сколько будет гостей? Подберу стол нужного размера.", None
        if member.capacity and party > member.capacity:
            options = _alternatives(session, business, now_local, None, min_capacity=party, hidden_staff=hidden_staff)
            text = f"Этот стол рассчитан на {member.capacity} гостей."
            text += (" Подойдут: " + "; ".join(options) + ". Какое время удобно?") if options else " Оставьте телефон — администратор подберёт стол."
            return text, None
    if usable and slot.seats > 1 and seats_needed(slot, party) > seats_left(slot):
        left = seats_left(slot)
        options = _alternatives(session, business, now_local, slot.staff_id, min_seats=seats_needed(slot, party), hidden_staff=hidden_staff)
        text = f"На это занятие осталось мест: {left}."
        text += (" Есть места: " + "; ".join(options) + ". Какое время удобно?") if options else " Оставьте телефон — администратор подберёт время."
        return text, None
    if not usable or not claim_slot(session, slot.id, seats_needed(slot, party)):
        options = _alternatives(session, business, now_local, slot.staff_id if slot else None, hidden_staff=hidden_staff,
                                on_day=named_day)
        if options:
            text = "Извините, это время уже занято. Свободно: " + "; ".join(options) + ". Какое удобно?"
        else:
            text = "Извините, это время уже занято. Оставьте удобное время — администратор перезвонит и подберёт другое."
        return text, None

    record_id = ""
    if external is not None and member.external_id:
        # Joop's checks passed and the slot is claimed here; now the salon's system checks it too, then records it.
        service = (data.get("service") or "").strip()[:200]
        # The claim is saved first, so Altegio's two calls never hold the database's write lock; a sync that lands
        # before the booking is saved leaves the slot alone (altegio.on_the_way). The mark carries the clock's time,
        # not the message's: `now` is when the message came, and the model may have thought for minutes since.
        altegio.on_the_way(slot.id, utcnow())
        free(session)
        try:
            record_id = altegio.push_booking(session, business, external, slot, member, service, name, phone,
                                             api_id=f"joop-{business.id}-{slot.id}")
        except Exception as exc:
            if not isinstance(exc, altegio.AltegioError):  # the claim is already saved: give the time back
                release_slot(session, slot.id, seats_needed(slot, party))
                free(session)
                raise
            log.warning("Altegio booking for %s failed: %s", business.slug, exc)
            if not exc.taken:
                when = fmt_slot(slot.start)
                release_slot(session, slot.id, seats_needed(slot, party))
                free(session)  # the time is free again whatever happens to the rest of this message
                raise _ExternalDown(when) from exc
            # Taken in Altegio (someone booked by phone or in the widget): the slot stays closed here as well.
            options = _alternatives(session, business, now_local, slot.staff_id, hidden_staff=hidden_staff)
            text = "Извините, это время уже занято. " + ("Свободно: " + "; ".join(options) + ". Какое удобно?" if options
                                                         else "Оставьте удобное время — администратор подберёт другое.")
            return text, None

    booking = Booking(
        business_id=business.id,
        slot_id=slot.id,
        conversation_id=conv.id,
        staff_id=member.id,
        staff_name=member.name,
        start=slot.start,
        service=(data.get("service") or "").strip()[:200],
        party_size=max(0, party),
        customer_name=name,
        customer_phone=phone,
        channel=channel,
        chat_id=conv.chat_id,
        created_at=now,
        created_off_hours=off,
        external_id=record_id,
    )
    session.add(booking)
    conv.customer_name = name
    conv.customer_phone = phone
    session.add(conv)
    session.flush()
    return reply, booking


def _time_the_number_missed(session: Session, business: Business, conv: Conversation, reply: str, chosen: datetime,
                            now: datetime) -> datetime | None:
    """The day and time the customer named and the model's reply repeats, where the number the model chose is for
    another time; None where the number fits or the code cannot tell.

    The customer's time:
    - The message being answered names one day and one time («на четверг в 15:00, Айбек, 0555…»): that one.
    - It names neither (a name and a phone number): the last message that named both.
    - It names a day or a time alone («давайте в 16:00», «лучше в пятницу»): the customer is choosing anew, and the
      code does not hold them to earlier words.
    Each message is read against the day it was sent: «завтра», written yesterday, is today. A message that came
    after the one being answered, while the model was thinking, is answered by its own reply and is not read here.

    The reply has to name that time and that day, and no other day, and not the time of the chosen number. Then the
    model's words and its number disagree, and the words are the customer's own. Where the reply names what it chose
    («в 15:00 занято, записала на 16:00», «вместо пятницы — на субботу»), or the customer's message holds a time that
    is not the visit's («вчера звонила в 15:00»), the model read the request, and the choice stays the model's."""
    rows = session.exec(
        select(Message.text, Message.created_at)
        .where(Message.conversation_id == conv.id, Message.role == "customer",
               Message.created_at >= now - HISTORY_WINDOW, Message.created_at <= now)
        .order_by(Message.id.desc())
        .limit(4)
    ).all()
    if not rows:
        return None
    sent = [(text or "", utc_to_local(at, business.timezone).date()) for text, at in rows]
    last, last_day = sent[0]
    wanted = named_time(last, last_day)
    if wanted is None and not names_a_day_or_a_time(last, last_day):
        wanted = next((t for t in (named_time(text, day) for text, day in sent[1:]) if t is not None), None)
    if wanted is None or wanted == chosen:
        return None
    times = confirmations.clock_times(reply)
    if f"{wanted:%H:%M}" not in times or (chosen.time() != wanted.time() and f"{chosen:%H:%M}" in times):
        return None
    day, weekday = (wanted.day, wanted.month), wanted.weekday()
    days = confirmations.named_days(reply, utc_to_local(now, business.timezone).date())
    weekdays = confirmations.weekdays(reply)
    if (days - {day}) or (weekdays - {weekday}) or not (day in days or weekday in weekdays):
        return None
    return wanted


_TO_CYRILLIC = [("sh", "ш"), ("ch", "ч"), ("zh", "ж"), ("kh", "х"), ("ya", "я"), ("yu", "ю"), ("ts", "ц")]
_LATIN = str.maketrans(dict(zip("abcdefghijklmnopqrstuvwxyz", "абкдефгхижклмнопкрстуввхиз")))
_FOLD = str.maketrans({"й": "и", "ы": "и", "ё": "е", "ң": "н", "ө": "о", "ү": "у", "ъ": None, "ь": None})


def _fold(text: str) -> str:
    text = text.lower()
    for latin, cyr in _TO_CYRILLIC:
        text = text.replace(latin, cyr)
    return text.translate(_LATIN).translate(_FOLD)


def _name_given(session: Session, conv: Conversation, name: str) -> bool:
    """Did the customer give this name (in a message or as their messenger name)? The model sometimes fills in
    a name nobody gave (eval run 25: booked "без имени" after "Запишите на стрижку, 0555 ..., завтра в 11")."""
    if conv.customer_name and _fold(name) == _fold(conv.customer_name):
        return True
    texts = session.exec(select(Message.text).where(Message.conversation_id == conv.id, Message.role == "customer")).all()
    hay = _fold(" ".join([*texts, conv.display_name]))  # the messenger profile name counts too
    return any(token[:4] in hay for token in re.findall(r"[^\W\d_]{2,}", _fold(name)))


def _booking_request(
    session: Session, business: Business, conv: Conversation, data: dict, reply: str, now: datetime, off: bool
) -> tuple[str, Lead | None]:
    """The customer wants an appointment but no slot was chosen: staff call back to confirm the time."""
    name = (data.get("name") or "").strip()[:120]
    phone = normalize_phone(data.get("phone"))
    if not name or not phone or not _name_given(session, conv, name):
        pack = get_pack(business.niche)
        return (ASK_REQUEST_CONTACTS if not pack.has("booking") else ASK_RESERVE_CONTACTS if pack.books_places
                else ASK_CONTACTS_REPLY), None
    conv.customer_name, conv.customer_phone = name, phone
    session.add(conv)
    service = (data.get("service") or "").strip()[:200]
    when = (data.get("preferred_time") or "").strip()[:200]
    if get_pack(business.niche).has("booking"):
        what = "бронь" if get_pack(business.niche).books_places else "запись"  # a table or a room is reserved
        summary = (f"Заявка на {what}: {service or what}" + (f", удобное время: {when}" if when else "")
                   + ". Перезвоните и подтвердите время.")
    else:  # a host for a date, a repair, a tour: no visit is booked here, the date and price are agreed by phone
        summary = (f"Заявка: {service or 'без уточнения'}" + (f", когда: {when}" if when else "")
                   + ". Перезвоните и подтвердите.")
    return reply, _add_lead(session, business, conv, "request", summary, now, off)


_MODE_WORDS = {"delivery": "delivery", "доставка": "delivery", "жеткирүү": "delivery",
               "pickup": "pickup", "самовывоз": "pickup", "өзү алып кетет": "pickup"}


def _order_mode(raw: object, address: str, pack: Pack) -> str:
    """The model's mode in any case or language; none or an unknown one with an address means delivery.
    A delivery the pack does not do falls back to its first mode (a pickup-only shop)."""
    mode = _MODE_WORDS.get(str(raw or "").strip().lower(), "")
    if not mode:
        mode = "delivery" if address else "pickup"
    return mode if mode in pack.order_modes else pack.order_modes[0]


MAX_QUANTITY = 50
ASK_ORDER_CONTACTS = "Чтобы оформить заказ, напишите, пожалуйста, имя и номер телефона."


def _try_order(
    session: Session, business: Business, pack: Pack, conv: Conversation, data: dict, reply: str,
    now: datetime, off: bool, channel: str, hidden_items: frozenset[int] = frozenset(),
    hidden_terms: frozenset[str] = frozenset(),
) -> tuple[str, Order | None, str]:
    """Check every line against the catalog and compute the total in code; the model never sets prices.
    `hidden_items` are sign-up example items (samples.Hidden): not in this customer's list, so not for sale.
    `hidden_terms`: the minimum order and the delivery fee are still the example's, so this order is not held to them."""
    name = (data.get("name") or "").strip()[:120]
    phone = normalize_phone(data.get("phone"))
    if not name or not phone:
        return ASK_ORDER_CONTACTS, None, ""
    address = (data.get("address") or "").strip()[:300]
    mode = _order_mode(data.get("mode"), address, pack)
    if mode == "pickup":
        address = ""  # a pickup order with an address reads as a delivery to the staff
    if mode == "delivery" and not address:
        return "Напишите, пожалуйста, адрес доставки.", None, ""

    lines: list[tuple[Service, int, str]] = []
    problems: list[str] = []
    runs: list[str] = []  # «Футболки с логотипом, тираж от 20 шт.»: priced by the manager, so a request, not an order
    wanted: dict[int, int] = {}  # the same item on two lines counts once against the shelf
    for line in data.get("lines") or []:
        item = session.get(Service, line.get("item_id")) if line.get("item_id") else None
        try:  # a model may send 2.5 or "2.5": whole pieces only, a fraction is never silently rounded into a price
            raw = float(line.get("quantity") or 0)
        except (TypeError, ValueError):
            raw = 0
        qty = int(raw) if raw == int(raw) else 0
        if item is None or item.business_id != business.id or item.id in hidden_items:
            problems.append("одной позиции нет в списке")
        elif not item.available:
            problems.append(f"«{item.name}» сейчас нет в наличии")
        elif not 1 <= qty <= MAX_QUANTITY:
            problems.append(f"количество «{item.name}» должно быть от 1 до {MAX_QUANTITY}")
        elif min_run(item) and pack.has("lead") and item.price_value is None:
            runs.append(item.name)
        elif min_run(item) and qty < min_run(item):
            problems.append(f"«{item.name}» — не меньше {min_run(item)} шт.")
        elif stock.short(item, wanted.get(item.id, 0) + qty):
            problems.append(stock.short(item, wanted.get(item.id, 0) + qty))  # code counts the shelf, not the model
        else:
            wanted[item.id] = wanted.get(item.id, 0) + qty
            lines.append((item, qty, (line.get("note") or "").strip()[:200]))
    if runs and not problems:
        rest = " Остальное могу оформить отдельным заказом." if lines else ""
        return (f"{', '.join(f'«{n}»' for n in dict.fromkeys(runs))} — это тираж, его цену рассчитает менеджер. "
                f"Напишите, сколько штук нужно, что нанести и к какому сроку, — передам заявку.{rest}"), None, ""
    if problems or not lines:
        detail = "; ".join(dict.fromkeys(problems)) or "в заказе нет позиций"
        return f"Не получилось оформить заказ: {detail}. Выберите, пожалуйста, из списка.", None, ""
    rx_note = ""
    if "prescription" in pack.features:  # the pharmacy marks what needs a prescription; the code decides delivery
        # A medicine written only in the comment or a line's note is still a prescription medicine for staff to add.
        free_text = " ".join([str(data.get("comment") or "")] + [str(x.get("note") or "") for x in (data.get("lines") or []) if isinstance(x, dict)])
        mentioned = prescription.named_in(free_text, list(session.exec(select(Service).where(Service.business_id == business.id)).all()))
        refusal, rx_note = prescription.check([item for item, _, _ in lines] + mentioned, mode)
        if refusal:
            return refusal, None, ""

    items_total = None if any(item.price_value is None for item, _, _ in lines) else sum(item.price_value * q for item, q, _ in lines)
    min_order, delivery_fee, free_delivery_from = samples.order_terms(business, hidden_terms)
    if items_total is not None and min_order and items_total < min_order:
        return (
            f"Минимальная сумма заказа — {_som(min_order)}, сейчас в заказе на {_som(items_total)}. "
            "Хотите что-нибудь добавить?"
        ), None, ""
    fee = 0
    if mode == "delivery" and delivery_fee:
        free = free_delivery_from and items_total is not None and items_total >= free_delivery_from
        fee = 0 if free else delivery_fee
    total = None if items_total is None else items_total + fee
    order = Order(
        business_id=business.id, conversation_id=conv.id, customer_name=name, customer_phone=phone, mode=mode,
        address=address, wanted_time=(data.get("time") or "").strip()[:100],
        comment=" ".join(x for x in ((data.get("comment") or "").strip()[:300], rx_note) if x),
        total=total, delivery_fee=fee, channel=channel, chat_id=conv.chat_id, created_at=now, created_off_hours=off,
    )
    session.add(order)
    session.flush()
    for item, qty, note in lines:
        session.add(OrderLine(order_id=order.id, item_id=item.id, name=item.name, quantity=qty, unit_price=item.price_value, note=note))
    conv.customer_name, conv.customer_phone = name, phone
    session.add(conv)
    session.flush()
    return reply, order, rx_note  # the composition and the total are added from the order (joop/confirmations.py)


_MIN_RUN = re.compile(r"(?:тираж|парти[яи])\s+(?:от\s+)?(\d+)\s*(?:шт|штук)", re.IGNORECASE)


def min_run(item: Service) -> int:
    """The smallest run an item's own name sets («тираж от 20 шт.», «партия от 100 штук»), else 0. A bare «от 10 шт.»
    may be a discount, so it sets nothing."""
    m = _MIN_RUN.search(item.name or "")
    return int(m.group(1)) if m else 0


def _som(value: int) -> str:
    return f"{value:,} сом".replace(",", " ")


def _order_note(session: Session, conv: Conversation, order: Order, off: bool) -> str:
    when = " (в нерабочее время)" if off else ""
    rows = session.exec(select(OrderLine).where(OrderLine.order_id == order.id).order_by(OrderLine.id)).all()
    items = [f"{r.quantity} × {r.name}" + (f" ({r.note})" if r.note else "") for r in rows]
    how = f"доставка: {order.address}" if order.mode == "delivery" else "самовывоз"
    total = _som(order.total) if order.total is not None else "сумму уточнить"
    if order.delivery_fee:
        total += f" (доставка {_som(order.delivery_fee)})"
    lines = [f"Новый заказ #{order.id}{when}", f"{order.customer_name}, {order.customer_phone}", *items,
             f"Итого: {total}; {how}" + (f"; к {order.wanted_time}" if order.wanted_time else "")]
    if order.comment:
        lines.append(f"Комментарий: {order.comment}")
    lines.append(f"Канал: {CHANNEL_LABELS.get(conv.channel, conv.channel)}")
    return "\n".join(lines)


def _qualified_lead(
    session: Session, business: Business, pack: Pack, conv: Conversation, data: dict, reply: str, now: datetime,
    off: bool,
) -> tuple[str, Lead | None]:
    name = (data.get("name") or "").strip()[:120]
    phone = normalize_phone(data.get("phone"))
    if not name or not phone or not _name_given(session, conv, name):
        return ASK_REQUEST_CONTACTS, None
    conv.customer_name, conv.customer_phone = name, phone
    session.add(conv)
    # the niche's own words: «Заявка на подбор / консультацию» read wrong for a removal company or a school
    lead = _add_lead(session, business, conv, "lead", f"{pack.lead_label or 'Заявка'}. Свяжитесь с клиентом.", now, off)
    lead.details = (data.get("details") or "").strip()[:1000]
    session.add(lead)
    return reply, lead


def _request_note(conv: Conversation, lead: Lead, off: bool, pack: Pack) -> str:
    """A visit's request is «на запись», a table's or a room's «на бронь» (as its summary says, #466); an event
    agency's or a tour's request is a plain «заявка»."""
    when = " (в нерабочее время)" if off else ""
    what = " на бронь" if pack.books_places else " на запись" if pack.has("booking") else ""
    return "\n".join(
        [
            f"Новая заявка{what}{when}",
            f"{lead.customer_name}, {lead.customer_phone}",
            lead.summary,
            f"Канал: {CHANNEL_LABELS.get(conv.channel, conv.channel)}",
        ]
    )


def _booking_note(business: Business, booking: Booking, off: bool) -> str:
    when = " (в нерабочее время)" if off else ""
    lines = [
        f"Новая {'бронь' if get_pack(business.niche).books_places else 'запись'} через ИИ{when}",
        f"{booking.customer_name}, {booking.customer_phone}",
        f"{booking.service or 'приём'} — {fmt_slot(booking.start)}, {booking.staff_name}",
        f"Канал: {CHANNEL_LABELS.get(booking.channel, booking.channel)}",
    ]
    deposit = deposits.note_line(business, booking)
    return "\n".join(lines + ([deposit] if deposit else []))


OUTAGE_WINDOW = timedelta(minutes=30)
OUTAGE_SUMMARY_EVERY = 10  # during an outage, one summary per this many unanswered customers


def _outage_notes(session: Session, business: Business, conv: Conversation, lead: Lead, now: datetime, off: bool) -> list[str]:
    """Staff notes for a failed model call. The first failure gets the full note; while failures go on, staff
    get a short summary every OUTAGE_SUMMARY_EVERY customers instead of one message per customer (when the
    API is down, every message fails). Every failure stays in the panel as a request either way."""
    before = session.exec(select(Lead.id).where(
        Lead.business_id == business.id, Lead.kind == "error", Lead.id != lead.id, Lead.created_at >= now - OUTAGE_WINDOW,
    )).all()
    if not before:
        return [_lead_note(business, conv, lead, off) + "\nЕсли ИИ не ответит и следующим клиентам, отдельных уведомлений не будет:"
                " пришлю сводку, а все такие сообщения будут в разделе «Заявки» панели."]
    if (len(before) + 1) % OUTAGE_SUMMARY_EVERY == 0:
        return [f"ИИ всё ещё не отвечает: за последние {int(OUTAGE_WINDOW.total_seconds() // 60)} минут без ответа "
                f"остались {len(before) + 1} сообщений клиентов. Ответьте им вручную — список в разделе «Заявки» панели."]
    return []


def _lead_note(business: Business, conv: Conversation, lead: Lead, off: bool) -> str:
    when = " (в нерабочее время)" if off else ""
    who = ", ".join(x for x in [lead.customer_name, lead.customer_phone] if x) or "имя не указано"
    lines = [
        ("Новый лид" if lead.kind == "lead" else "Заявка администратору") + when,
        lead.summary,
        *([lead.details] if lead.details else []),
        f"Клиент: {who}",
        f"Канал: {CHANNEL_LABELS.get(conv.channel, conv.channel)}",
    ]
    return "\n".join(lines)
