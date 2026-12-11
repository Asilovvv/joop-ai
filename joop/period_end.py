"""The owner hears that the AI is about to stop before it stops, and staff see the customers who write after.

Before this, a trial or a paid month ran out in silence: the morning summary said nothing, the AI went quiet three
days later (billing.GRACE_DAYS), and a customer writing in Telegram or the site chat was seen by nobody, since those
chats are read only by the bot. Now:
- the morning summary carries one line at each step: three days left, the last day, the waiting days, the stop; each
  is said once for the period it is about (Subscription.end_told), and a payment starts the count again;
- after the stop, every message from a chat only the bot reads goes to staff as a note, with the reason and the link
  to pay (`stopped_note`), like the messages of a chat where staff answer by hand.

A cancelled subscription gets none of this: cancelling promises no reminders to pay (billing.cancel). The free plan
never ends; a suspended business was stopped by the founder on purpose.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlmodel import Session

from . import billing, free_plan
from .lang import plural
from .models import Business, Conversation, Subscription
from .niches import get_pack
from .timeutil import utc_to_local

log = logging.getLogger(__name__)

STAGES = ("soon", "last", "waiting", "stopped")
WARN_DAYS = 3  # «осталось три дня»: enough to pay by transfer, which the founder confirms by hand
TOLD_STOP_FOR = timedelta(days=7)  # a business that stopped long ago (before this existed) is not told today


def _period(sub: Subscription, now: datetime, *, stopped_long_ago: bool = False) -> tuple[str, datetime, billing.State] | None:
    """The step this subscription is at and the end it is about, or None when there is nothing to say.
    `stopped_long_ago`: a stop of weeks ago still counts (the panel's line), not only a fresh one (the summary's)."""
    if sub.status == "suspended" or sub.plan == "free" or sub.cancelled_at is not None:
        return None
    st = billing.state(sub, now)
    if st.code == "active":
        end = sub.paid_until
    elif st.code == "trial":
        end = sub.trial_ends_at
    elif st.code in ("grace", "expired"):
        end, _ = billing.last_end(sub)
    else:
        return None
    if end is None:
        return None
    if st.code in ("active", "trial"):
        if st.days_left > WARN_DAYS:
            return None
        return ("last" if st.days_left <= 1 else "soon"), end, st
    if st.code == "grace":
        return "waiting", end, st
    if not stopped_long_ago and now - (end + timedelta(days=billing.GRACE_DAYS)) > TOLD_STOP_FOR:
        return None
    return "stopped", end, st


def _pay_line(session: Session, business: Business, sub: Subscription, base_url: str, price_som: int) -> str:
    link = f"{base_url.rstrip('/')}/panel/billing" if base_url else "панель → «Оплата»"
    price = billing.price_for(sub, price_som)
    som = f"{price:,}".replace(",", " ")
    line = f"Оплатить ({som} сом в месяц): {link}" if price else f"Оплатить: {link}"
    if free_plan.eligible(session, business.id):
        line += f"\nВ разделе «{get_pack(business.niche).resource_label}» у вас одна строка — можно перейти на бесплатный тариф, там же."
    return line


def _what(sub: Subscription, now: datetime | None = None) -> str:
    """The period that is running or last ran: a trial given after a paid month is a trial."""
    if now is not None:
        code = billing.state(sub, now).code
        if code in ("active", "trial"):
            return "Оплаченный период" if code == "active" else "Пробный период"
    return "Оплаченный период" if billing.last_end(sub)[1] else "Пробный период"


def notice(session: Session, business: Business, now: datetime, base_url: str = "", price_som: int = 0) -> str | None:
    """The line for the morning summary, once per step and period; marks it said. None: nothing to say today."""
    sub = billing.get_subscription(session, business.id)
    found = _period(sub, now) if sub else None
    if found is None:
        return None
    stage, end, st = found
    key = f"{end:%Y-%m-%dT%H:%M}"
    told_end, _, told_stage = (sub.end_told or "").partition("/")
    if told_end == key and told_stage in STAGES and STAGES.index(told_stage) >= STAGES.index(stage):
        return None
    local_end = utc_to_local(end, business.timezone)
    stop = utc_to_local(end + timedelta(days=billing.GRACE_DAYS), business.timezone)
    what = _what(sub, now)
    if stage in ("soon", "last"):
        head = (f"{what} «{business.name}» заканчивается {local_end:%d.%m} в {local_end:%H:%M} — "
                f"осталось {st.days_left} {plural(st.days_left, 'день', 'дня', 'дней')}. "
                f"Без оплаты ИИ ответит клиентам ещё {billing.GRACE_DAYS} {plural(billing.GRACE_DAYS, 'день', 'дня', 'дней')}, "
                f"а {stop:%d.%m} остановится.")
    elif stage == "waiting":
        head = (f"{what} «{business.name}» закончился {local_end:%d.%m}. ИИ отвечает клиентам до {stop:%d.%m} "
                f"{stop:%H:%M}, потом остановится: клиенты в Telegram и в чате на сайте останутся без ответа.")
    else:
        head = (f"ИИ-администратор «{business.name}» остановлен {stop:%d.%m}: {what.lower()} закончился. "
                "Клиентам никто не отвечает сам; их сообщения из Telegram и с сайта будут приходить сюда, "
                "ответьте им из панели. Оплатите — и ИИ сразу снова отвечает.")
    sub.end_told = f"{key}/{stage}"
    session.add(sub)
    waiting = billing.pending_transfer(session, business.id, now)
    return head + "\n" + (_waiting_line(waiting) if waiting else _pay_line(session, business, sub, base_url, price_som))


def _waiting_line(payment) -> str:
    return (f"Заявка на оплату №{payment.id} ждёт подтверждения перевода: подписка продлится, как только он придёт. "
            "Уже перевели — ничего делать не нужно.")


def why_stopped(session: Session, business: Business, now: datetime) -> str:
    """Why the AI did not answer, in a few words, for a note to staff."""
    sub = billing.get_subscription(session, business.id)
    if sub is None:
        return "ИИ не отвечает"
    if sub.status == "suspended":
        return "ИИ не отвечает: доступ приостановлен, напишите нам"
    if sub.plan == "free":
        return "ИИ не отвечает: бесплатный тариф — для одного мастера, а их сейчас больше"
    if sub.cancelled_at is not None:
        return "ИИ не отвечает: подписка отменена"
    return f"ИИ не отвечает: {_what(sub).lower()} закончился и не оплачен"


def stopped_note(session: Session, business: Business, conv: Conversation, text: str, now: datetime,
                 base_url: str = "") -> str:
    """A customer wrote in a chat only the bot reads while the AI is stopped for payment: staff see it here."""
    who = conv.customer_name or conv.display_name or "Клиент"
    where = {"telegram": "Telegram", "web": "чат на сайте"}.get(conv.channel, conv.channel)
    body = text if len(text) <= 300 else text[:299] + "…"
    base = base_url.rstrip("/")
    answer = f"{base}/panel/conversations/{conv.id}" if base else "панель → «Диалоги»"
    sub = billing.get_subscription(session, business.id)
    waiting = billing.pending_transfer(session, business.id, now)
    if sub is not None and sub.status == "suspended":
        tail = ""  # paying does not lift it: the banner has no link either
    elif waiting:
        tail = "\n" + _waiting_line(waiting)
    else:
        tail = "\nОплатить: " + (f"{base}/panel/billing" if base else "панель → «Оплата»")
    return f"{who} пишет ({where}): «{body}»\n{why_stopped(session, business, now)}. Ответить: {answer}{tail}"


@dataclass
class Banner:
    level: str  # warn: about to stop; error: the AI does not answer customers now
    text: str
    pay: bool = True  # the owner gets the link to «Оплата»; staff are asked to tell the owner


def banner(session: Session, business: Business, now: datetime) -> Banner | None:
    """The line on top of every panel page while the AI is about to stop or has stopped for the subscription.

    Unlike the summary, it is a state, not a reminder: a cancelled subscription shows it too once the AI is quiet,
    since whoever opens «Диалоги» must know nobody answers for them."""
    sub = billing.get_subscription(session, business.id)
    if sub is None:
        return None
    if sub.status == "suspended":
        return Banner("error", "ИИ не отвечает клиентам: доступ приостановлен. Напишите нам.", pay=False)
    if sub.plan == "free":
        if free_plan.eligible(session, business.id):
            return None
        n = len(free_plan.active_staff(session, business.id))
        return Banner("error", f"ИИ не отвечает клиентам: бесплатный тариф — для одного мастера, а работают {n}. "
                               "Оплатите подписку или оставьте одного мастера в «Расписании».")
    if sub.cancelled_at is not None:
        if billing.state(sub, now).active:
            return None
        return Banner("error", "ИИ не отвечает клиентам: подписка отменена. Сообщения из Telegram и с сайта приходят "
                               "вам — отвечайте в «Диалогах». Возобновить можно в «Оплате».")
    found = _period(sub, now, stopped_long_ago=True)
    if found is None:
        return None
    shown = _banner_for(found, sub, business, now)
    waiting = billing.pending_transfer(session, business.id, now)
    if waiting:  # already paid by transfer: not «pay», but «it is on its way»
        return Banner(shown.level, f"{shown.text} {_waiting_line(waiting)}", pay=False)
    return shown


def _banner_for(found, sub: Subscription, business: Business, now: datetime) -> Banner:
    stage, end, st = found
    local_end = utc_to_local(end, business.timezone)
    stop = utc_to_local(end + timedelta(days=billing.GRACE_DAYS), business.timezone)
    what = _what(sub, now)
    if stage in ("soon", "last"):
        return Banner("warn", f"{what} заканчивается {local_end:%d.%m} в {local_end:%H:%M} — осталось {st.days_left} "
                              f"{plural(st.days_left, 'день', 'дня', 'дней')}. Без оплаты ИИ остановится {stop:%d.%m}.")
    if stage == "waiting":
        return Banner("warn", f"{what} закончился {local_end:%d.%m}. ИИ отвечает клиентам до {stop:%d.%m} {stop:%H:%M}, "
                              "потом остановится.")
    return Banner("error", f"ИИ не отвечает клиентам с {stop:%d.%m}: {what.lower()} закончился. Сообщения из Telegram "
                           "и с сайта приходят вам — отвечайте в «Диалогах».")


def paid_note(session: Session, business: Business, payment) -> str:
    """For staff, once a payment is in: what came and until when the AI works."""
    sub = billing.get_subscription(session, business.id)
    until = utc_to_local(sub.paid_until, business.timezone) if sub and sub.paid_until else None
    som = f"{payment.amount_som:,}".replace(",", " ")
    tail = f" ИИ-администратор «{business.name}» оплачен до {until:%d.%m.%Y}." if until else ""
    return f"Оплата {som} сом получена, спасибо!{tail}"


def tell_paid(rt, business_id: int, payment_id: int) -> int:
    """The owner and staff hear that the payment arrived (a card, or a transfer the founder confirmed); before, they
    learned it only by opening «Оплата». Returns messages sent."""
    from .db import new_session
    from .dispatch import notify_admins
    from .models import Payment

    try:
        with new_session() as s:
            business, payment = s.get(Business, business_id), s.get(Payment, payment_id)
            if business is None or payment is None or payment.status != "paid":
                return 0
            note = paid_note(s, business, payment)
        return notify_admins(rt, business, [note])
    except Exception:  # the payment is saved; a failed note must not fail the request that saved it
        log.exception("Could not tell business %s about payment %s", business_id, payment_id)
        return 0
