"""Background jobs: reminders the day before an appointment and the morning summary for staff."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, time, timedelta

from sqlmodel import Session, select

from . import altegio, api, billing, broadcasts, business_os, cash, confirm, crm, demo_companies, deposits, founder_calls, founder_digest, funnel, health, holds, holidays, missed_calls, nudges, offsite, ops, period_end, recovery, reorders, restock, samples, trust, unfinished
from . import gaps as empty_slots
from . import weekly_review
from .db import free, new_session
from . import dispatch
from .dispatch import notify_admins
from .faq_gaps import SHOWN as GAPS_SHOWN, open_gaps
from .followups import _kyrgyz, can_write, send_return_invites, send_review_requests
from .models import Booking, Business, Conversation, Message, Order, Stay
from .niches import get_pack
from .runtime import Runtime
from .stats import TEST_CHANNEL, activity, not_test, real_messages, test_conversations
from .timeutil import fmt_slot, utc_to_local, utcnow

log = logging.getLogger(__name__)

JOB_WINDOW_HOURS = 3  # a job may run late (server restart), but not at night
SERVICE_WINDOW = timedelta(hours=23)  # Meta allows free-form messages within 24h of the customer's last message
TOKEN_REFRESH_EVERY = timedelta(days=7)  # Instagram user tokens expire after 60 days unless refreshed


def _due(hour_now: int, target: int) -> bool:
    return target <= hour_now < target + JOB_WINDOW_HOURS


def reminder_text(business: Business, booking: Booking, kyrgyz: bool = False) -> str:
    if get_pack(business.niche).books_places:
        # A table or a room is reserved, nobody «записан» to a café; and what is reserved is not a «специалист».
        first = (f"Эскертебиз: эртең, {confirm.fmt_slot_ky(booking.start)}, «{business.name}» брондооңуз бар"  # проверить носителем
                 if kyrgyz else f"Напоминаем: завтра, {fmt_slot(booking.start)}, у вас бронь в «{business.name}»")
        if booking.service:
            first += f" ({booking.service})"
        if booking.staff_name:
            first += f": {booking.staff_name}"
        parts = [first]
        if address := samples.customer_contact(business, "address"):  # not the sign-up example's
            parts.append(f"{'Дарек' if kyrgyz else 'Адрес'}: {address}")
        return ". ".join(parts) + ". " + (confirm.ASK_KY if kyrgyz else confirm.ASK_RU)
    if kyrgyz:
        parts = [f"Эскертебиз: эртең, {confirm.fmt_slot_ky(booking.start)}, сиз «{business.name}» жазылгансыз"]
        if booking.service:
            parts[0] += f" ({booking.service})"
        if booking.staff_name:
            parts.append(f"Адис: {booking.staff_name}")
        if address := samples.customer_contact(business, "address"):  # not the sign-up example's
            parts.append(f"Дарек: {address}")
        return ". ".join(parts) + ". " + confirm.ASK_KY
    parts = [f"Напоминаем: завтра, {fmt_slot(booking.start)}, вы записаны в «{business.name}»"]
    if booking.service:
        parts[0] += f" ({booking.service})"
    if booking.staff_name:
        parts.append(f"Специалист: {booking.staff_name}")
    if address := samples.customer_contact(business, "address"):
        parts.append(f"Адрес: {address}")
    return ". ".join(parts) + ". " + confirm.ASK_RU


def _send_reminder(session: Session, rt: Runtime, business: Business, booking: Booking, now_utc: datetime) -> str:
    """"sent": the text with the question went out; "template": the approved WhatsApp template, which asks nothing; "": nothing."""
    conv = session.get(Conversation, booking.conversation_id) if booking.conversation_id else None
    text = reminder_text(business, booking, bool(conv) and _kyrgyz(session, conv.id))
    sent = ""
    free(session)  # the reminders before this one are stored; WhatsApp or Telegram may take seconds to answer
    if can_write(booking.channel, booking.chat_id, conv.last_customer_at if conv else None, now_utc):
        client = rt.channel_client(business, booking.channel)
        sent = "sent" if client and client.send_text(booking.chat_id, text) else ""
    if not sent and booking.channel == "whatsapp" and business.wa_reminder_template:
        # Outside the 24-hour window WhatsApp only allows approved templates.
        client = rt.whatsapp(business)
        params = [booking.customer_name or "клиент", fmt_slot(booking.start), booking.staff_name or business.name]
        sent = "template" if client and client.send_template(booking.chat_id, business.wa_reminder_template, business.wa_template_lang, params) else ""
    if sent == "sent" and conv is not None:
        session.add(Message(business_id=business.id, conversation_id=conv.id, role="ai", text=text, created_at=now_utc))
    return sent


def send_reminders(session: Session, rt: Runtime, business: Business, now_utc: datetime) -> dict[str, int]:
    now_local = utc_to_local(now_utc, business.timezone)
    day = datetime.combine((now_local + timedelta(days=1)).date(), time.min)
    bookings = session.exec(
        select(Booking)
        .where(
            Booking.business_id == business.id,
            Booking.status == "booked",
            Booking.start >= day,
            Booking.start < day + timedelta(days=1),
            Booking.reminder_status == "",
            Booking.channel != TEST_CHANNEL,  # a test booking has nobody to remind: no "remind by hand" note either
        )
        .order_by(Booking.start)
    ).all()
    manual: list[Booking] = []
    for booking in bookings:
        try:
            ok = _send_reminder(session, rt, business, booking, now_utc)
        except Exception:  # one odd booking must not leave the customers after it without a reminder
            session.rollback()
            log.exception("Reminder for booking %s of %s failed", booking.id, business.slug)
            ok = ""
        booking.reminder_status = ok or "manual"
        session.add(booking)
        free(session)  # kept at once: a failure later in the round must not send this reminder again
        if not ok:
            manual.append(booking)
    if manual:
        lines = ["Напомните вручную о записи на завтра:"]
        lines += [f"{b.start:%H:%M} — {b.customer_name}, {b.customer_phone or 'телефон не указан'} ({b.staff_name})" for b in manual]
        notify_admins(rt, business, ["\n".join(lines)], session=session)
    return {"sent": len(bookings) - len(manual), "manual": len(manual)}


HOLD = timedelta(hours=24)  # ready for pickup longer than this: a reserve nobody collected


def held_too_long(session: Session, business: Business, now_utc: datetime) -> list[Order]:
    """Pickup orders marked «Готов к выдаче» more than a day ago. A new or accepted order is not ready yet:
    the customer was told so, it is not theirs to collect."""
    return list(session.exec(select(Order).where(
        Order.business_id == business.id, Order.mode == "pickup", Order.status == "sent",
        Order.sent_at.is_not(None), Order.sent_at < now_utc - HOLD, not_test(Order, business.id),
    ).order_by(Order.id)).all())


def digest_text(session: Session, business: Business, now_utc: datetime) -> str | None:
    stats = activity(session, business.id, now_utc - timedelta(hours=24))
    now_local = utc_to_local(now_utc, business.timezone)
    day = datetime.combine(now_local.date(), time.min)
    today = session.exec(
        select(Booking)
        .where(
            Booking.business_id == business.id,
            Booking.status == "booked",
            Booking.start >= day,
            Booking.start < day + timedelta(days=1),
            Booking.channel != TEST_CHANNEL,
        )
        .order_by(Booking.start)
    ).all()
    pack = get_pack(business.niche)
    hotel, halls = pack.has("stay"), pack.by_day
    arriving = session.exec(select(Stay).where(  # a hotel's day: who checks in; a hall's: today's events (joop/stays.py)
        Stay.business_id == business.id, Stay.status == "booked", Stay.check_in == now_local.date(),
        Stay.channel != TEST_CHANNEL,  # like today's visits: a Telegram test booking holds a real date (PR #141)
    ).order_by(Stay.id)).all() if hotel else []
    tests = set(session.exec(test_conversations(business.id)).all()) if today or arriving else set()

    def mark(row) -> str:  # the owner's own test chats: listed, because they hold a real time or date
        return " (тест)" if row.conversation_id in tests else ""

    money = cash.digest_line(session, business, now_local)
    held = held_too_long(session, business, now_utc) if pack.has("order") else []
    if not stats["conversations"] and not stats["leads"] and not today and not arriving and not money and not held:
        return None
    if hotel:
        made = f"броней {pack.stay_noun} через ИИ {stats['stays']} (в нерабочее время {stats['off_hours_stays']}), "
    elif pack.orders_first:  # a shop: its results are orders; it has no bookings to count
        made = f"заказов через ИИ {stats['orders']}, "
    elif not pack.has("booking"):  # a taxi, an event agency: its results are requests, nothing is booked
        made = f"заявок через ИИ {stats['requests'] + stats['qualified']}, "
    else:
        made = f"записей через ИИ {stats['bookings']} (в нерабочее время {stats['off_hours_bookings']}), "
    # A request the AI qualified is counted once: among the AI's results where it is one, as the weekly report does.
    for_staff = stats["leads"] - stats["qualified"] if made.startswith("заявок") else stats["leads"]
    lines = [
        f"Сводка «{business.name}» на {now_local:%d.%m}",
        f"За сутки: диалогов {stats['conversations']} (в нерабочее время {stats['off_hours_conversations']}), "
        f"{made}заявок администратору {for_staff}.",
    ]
    still_open = nudges.open_count(session, business, now_utc)
    if still_open:
        lines.append(f"Не закрыто заявок: {still_open} — ответьте клиентам и отметьте «Готово» в разделе «Заявки».")
    silent = confirm.unconfirmed(today)
    if silent:
        lines.append(confirm.digest_line(silent))
    if money:
        lines.append(money)
    if held:  # a reserve the customer never collected keeps the goods off sale until someone acts
        lines.append("Готовые заказы не забрали больше суток: " + ", ".join(f"№{o.id} ({o.customer_name})" for o in held[:5])
                     + (f" и ещё {len(held) - 5}" if len(held) > 5 else "")
                     + " — напомните клиенту, выдайте или отмените в разделе «Заказы»"
                     + (": при отмене товар вернётся на склад." if pack.orders_first else "."))
    if hotel and halls:
        if arriving:
            lines.append("Сегодня мероприятия:")
            lines += [f"{st.room_name} — {st.customer_name}, {st.customer_phone}, гостей: {st.guests}{mark(st)}" for st in arriving]
        else:
            lines.append("Мероприятий на сегодня в системе нет.")
    elif hotel and pack.rental:
        if arriving:
            lines.append("Сегодня выдаём машины:")
            lines += [f"{st.customer_name}, {st.customer_phone} — {st.room_name}, до {st.check_out:%d.%m}{mark(st)}" for st in arriving]
        else:
            lines.append("Выдач машин на сегодня в системе нет.")
    elif hotel:
        if arriving:
            lines.append("Сегодня заезжают:")
            lines += [f"{st.customer_name}, {st.customer_phone} — {st.room_name}, гостей: {st.guests}, до {st.check_out:%d.%m}{mark(st)}"
                      for st in arriving]
        else:
            lines.append("Заездов на сегодня в системе нет.")
    elif today:
        lines.append("Сегодня записаны:")
        lines += [f"{b.start:%H:%M} — {b.customer_name}, {b.customer_phone} — {b.service or 'приём'} ({b.staff_name})"
                  + (" ✓" if b.confirmed_at else "") + mark(b) for b in today]
    elif pack.has("booking"):
        lines.append("Записей на сегодня в системе нет.")
    return "\n".join(lines)


def weekly_report_text(session: Session, business: Business, now_utc: datetime) -> str | None:
    """Monday report for the owner: what the AI did in 7 days, so the value of the subscription is visible."""
    st = activity(session, business.id, now_utc - timedelta(days=7))
    if not st["conversations"]:
        return None
    results = st["bookings"] + st["stays"] + st["requests"] + st["orders"] + st["qualified"]
    lines = [
        f"Итоги недели «{business.name}»: ИИ-администратор",
        f"Ответил {st['conversations']} клиентам, из них {st['off_hours_conversations']} — в нерабочее время, когда никого не было на месте.",
    ]
    parts = []
    place = get_pack(business.niche).books_places  # a café's or a karaoke's tables and rooms: «брони», as its staff notes say
    if st["bookings"]:
        parts.append(f"{'броней' if place else 'записей'} {st['bookings']} (ночью и в выходные: {st['off_hours_bookings']})")
    if st["stays"]:
        what = f"броней {get_pack(business.niche).stay_noun}"
        parts.append(f"{what} {st['stays']} (ночью и в выходные: {st['off_hours_stays']})")
    if st["requests"]:
        what = "заявок на бронь" if place else "заявок на запись" if get_pack(business.niche).has("booking") else "заявок"
        parts.append(f"{what} {st['requests']}")
    if st["orders"]:
        parts.append(f"заказов {st['orders']}")
    if st["qualified"]:
        parts.append(f"заявок с ответами на вопросы {st['qualified']}")
    if parts:
        lines.append("Оформил: " + ", ".join(parts) + ".")
    questions = st["leads"] - st["qualified"]
    if questions:
        lines.append(f"Передал вам {questions} вопросов, на которые нужен человек.")
    invited, returned = empty_slots.week_numbers(session, business, now_utc - timedelta(days=7))
    if invited:
        lines.append(f"Пригласили в пустые окна: {invited}, записались: {returned}.")
    chased, came = unfinished.week_numbers(session, business, now_utc - timedelta(days=7))
    if chased:
        lines.append(f"Напомнили о себе {_ru(chased, 'клиенту', 'клиентам', 'клиентам')}, "
                     f"{'который спросил и замолчал' if chased == 1 else 'которые спросили и замолчали'}; записались после этого: {came}.")
    since = now_utc - timedelta(days=7)
    told, again, money = reorders.results(session, business.id, since)
    if told:
        lines.append(f"Напомнили повторить заказ: {told}, заказали снова: {again}" + (f" на {_som(money)} сом." if money else "."))
    told, bought, money = restock.results(session, business.id, since)
    if told:
        lines.append(f"Сообщили о поступлении товара: {told}, купили: {bought}" + (f" на {_som(money)} сом." if money else "."))
    calls, written, replied, booked = missed_calls.results(session, business, since)
    if calls:
        lines.append(f"Пропущенных звонков: {calls}" + (
            f"; Joop написал звонившим в WhatsApp: {written}, ответили: {replied}, записались или заказали: {booked}."
            if written else " — все переданы вам, чтобы перезвонить."))
    if results:
        lines.append(f"Итого {results} готовых обращений без участия администратора.")
    gaps = open_gaps(session, business, now_utc)
    if gaps:
        many = "не меньше " if len(gaps) >= GAPS_SHOWN else ""
        lines.append(f"Вопросы клиентов, на которые у ИИ не было ответа: {many}{len(gaps)} (панель, раздел «Вопросы»). "
                     "Ответьте один раз — и дальше ИИ будет отвечать на них сам.")
    review = weekly_review.pending(session, business, now_utc)
    if review:
        many = "не меньше " if len(review) >= weekly_review.SHOWN else ""
        lines.append(f"Разбор недели: {many}{_ru(len(review), 'диалог', 'диалога', 'диалогов')}, где ИИ ответил, а клиент ушёл "
                     "без результата (панель, «Вопросы» → «Разбор недели»). Если ИИ ответил не так, напишите, как надо.")
    return "\n".join(lines)


MONTHS = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")


def _som(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def _ru(n: int, one: str, few: str, many: str) -> str:
    """Russian plural: 1 запись, 2 записи, 5 записей (11–14 take the "many" form)."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} {few}"
    return f"{n} {many}"


def monthly_report_text(session: Session, business: Business, now_utc: datetime) -> str | None:
    """On the 1st: what the AI did last month and what it brought, valued at the business's own prices.

    Only exact prices count: a booking whose service has one price in the price list, and orders whose total
    the code computed. Bookings without such a price are named, not guessed."""
    from sqlalchemy import func

    from .models import Lead, Order, Service
    from .timeutil import local_to_utc

    from .timeutil import local_to_utc

    now_local = utc_to_local(now_utc, business.timezone)
    first_this = datetime.combine(now_local.date().replace(day=1), time.min)
    first_last = (first_this - timedelta(days=1)).replace(day=1)
    since, until = local_to_utc(first_last, business.timezone), local_to_utc(first_this, business.timezone)
    lines = period_lines(session, business, since, until)
    if lines is None:
        return None
    return "\n".join([f"Итоги за {MONTHS[first_last.month - 1]} «{business.name}»: ИИ-администратор", *lines])


def period_lines(session: Session, business: Business, since: datetime, until: datetime) -> list[str] | None:
    """What the AI did between two UTC moments, valued at the business's own prices; None when nobody wrote.

    Only exact prices count: a booking whose service has one price in the price list, and orders whose total
    the code computed. Bookings without such a price are named, not guessed."""
    from sqlalchemy import func

    from .models import Lead, Order, Service

    window = (Message.business_id == business.id, Message.role == "customer", Message.created_at >= since, Message.created_at < until,
              real_messages(business.id))
    conversations = session.exec(select(func.count(func.distinct(Message.conversation_id))).where(*window)).one() or 0
    if not conversations:
        return None
    off_conversations = session.exec(select(func.count(func.distinct(Message.conversation_id))).where(
        *window, Message.off_hours == True)).one() or 0  # noqa: E712
    handoffs = session.exec(select(func.count()).select_from(Lead).where(
        Lead.business_id == business.id, Lead.kind == "handoff", Lead.created_at >= since, Lead.created_at < until,
        not_test(Lead, business.id))).one() or 0
    prices = {s.name.casefold(): s.price_value for s in session.exec(select(Service).where(
        Service.business_id == business.id, Service.price_value != None)).all()}  # noqa: E711
    bookings = session.exec(select(Booking).where(Booking.business_id == business.id, Booking.source == "ai",
                                                  Booking.created_at >= since, Booking.created_at < until,
                                                  not_test(Booking, business.id))).all()
    valued = []
    for b in bookings:  # an accepted add-on (joop/upsell.py) is "Маникюр + Дизайн": the base price plus the add-on's
        name, extra = b.service or "", 0
        if b.upsell_status == "accepted" and " + " in name:
            name, extra = name.rsplit(" + ", 1)[0], b.upsell_price
        if name and name.casefold() in prices:
            valued.append(prices[name.casefold()] + extra)
    added = [b for b in bookings if b.upsell_status == "accepted"]
    orders = session.exec(select(Order).where(Order.business_id == business.id, Order.created_at >= since,
                                              Order.created_at < until, Order.status != "cancelled",
                                              not_test(Order, business.id))).all()
    order_sum = sum(o.total for o in orders if o.total)
    total = sum(valued) + order_sum
    lines = [f"Ответил {_ru(conversations, 'клиенту', 'клиентам', 'клиентам')}, из них {off_conversations} — в нерабочее время."]
    off_bookings = sum(1 for b in bookings if b.created_off_hours)
    if bookings:
        lines.append(f"Записал сам {_ru(len(bookings), 'клиента', 'клиентов', 'клиентов')}"
                     + (f", из них {off_bookings} — ночью и в выходные." if off_bookings else "."))
    if orders:
        lines.append(f"Оформил заказов: {len(orders)}.")
    if total:
        rest = len(bookings) - len(valued)
        lines.append(f"По ценам вашего прайса это около {_som(total)} сом"
                     + (f" (ещё {_ru(rest, 'запись', 'записи', 'записей')} — услуги без точной цены, не посчитаны)." if rest > 0 else "."))
    if added:
        lines.append(f"Допродажа: {_ru(len(added), 'дополнительная услуга', 'дополнительные услуги', 'дополнительных услуг')} "
                     f"к записям — ещё {_som(sum(b.upsell_price for b in added))} сом.")
    if handoffs:
        lines.append(f"Передал вам {_ru(handoffs, 'вопрос', 'вопроса', 'вопросов')}, на которые нужен человек.")
    return lines


def first_week_report_text(session: Session, business: Business, now_utc: datetime, price_som: int = 0) -> str | None:
    """Once, on the morning after the seventh day with real customers: the week in numbers and what it would cost.

    The strategy's day-7 report: by the end of the trial week the owner has a figure, not a feeling. Sent once
    (Business.first_week_report_at); nothing when nobody wrote."""
    started = trust.first_live_at(session, business)
    if started is None or business.first_week_report_at is not None or now_utc - started < timedelta(days=7):
        return None
    lines = period_lines(session, business, started, now_utc)
    if lines is None:
        return None
    sub = billing.get_subscription(session, business.id)
    st = billing.state(sub, now_utc) if sub else None
    tail = []
    if st and st.code == "trial":
        tail.append(f"Пробный период: ещё {_ru(st.days_left, 'день', 'дня', 'дней')}.")
    if st and st.code == "free":
        tail.append("Вы на бесплатном тарифе для одного мастера — без срока.")
    elif sub and sub.cancelled_at and sub.trial_ends_at:
        tail.append(f"Подписка отменена: ИИ остановится {utc_to_local(sub.trial_ends_at, business.timezone):%d.%m}. "
                    "Передумаете — «Возобновить» в панели, раздел «Оплата».")
    elif price_som:
        tail.append(f"Подписка — {_som(price_som)} сом в месяц, отменить можно в любой момент: панель → «Оплата».")
    tail.append("Если что-то отвечает не так — впишите ответ в «Вопросы» или напишите мне, поправлю в тот же день.")
    business.first_week_report_at = now_utc
    return "\n".join([f"Первая неделя с ИИ-администратором «{business.name}» — итоги", *lines, *tail])


def refresh_instagram_token(rt: Runtime, business: Business, now_utc: datetime) -> bool | None:
    """Swap the Instagram token for a fresh one weekly. None = nothing to do, False = failed (retry tomorrow)."""
    if not business.ig_access_token:
        return None
    last = business.ig_token_refreshed_at
    if last is not None and now_utc - last < TOKEN_REFRESH_EVERY:
        return None
    client = rt.instagram(business)
    if client is None:
        return None
    token = client.refresh_token()
    if token:
        business.ig_access_token = token
        business.ig_token_refreshed_at = now_utc
        return True
    business.ig_token_refreshed_at = now_utc - TOKEN_REFRESH_EVERY + timedelta(days=1)
    log.warning("Instagram token for %s was not refreshed; will retry tomorrow", business.slug)
    return False


def sync_altegio(session: Session, rt: Runtime, business: Business, now_utc: datetime) -> bool:
    """Refresh prices, team and free times from Altegio; a failure is kept for the panel and retried next time."""
    client = rt.altegio(business)
    if client is None:
        business.altegio_error = "Нет ключа Altegio: задайте ALTEGIO_PARTNER_TOKEN на сервере или ключ салона в панели."
        business.altegio_synced_at = now_utc
        session.add(business)
        return False
    free(session)  # earlier jobs' writes are saved; Altegio's calls (fetched first) never hold the write lock
    try:
        with session.begin_nested():
            altegio.sync(session, business, client, now_utc)
        return True
    except altegio.AltegioError as exc:
        log.warning("Altegio sync for %s failed: %s", business.slug, exc)
        business.altegio_error = f"Altegio не ответил ({exc.status or 'нет связи'}). Повторим через 10 минут."
        business.altegio_synced_at = now_utc
        session.add(business)
        return False
    except Exception:
        # Anything else (the database busy, a bug) is kept for the panel too and waits its ten minutes like a failed
        # call: left unmarked, the sync was due again at every tick and asked Altegio up to 120 times a minute.
        log.exception("Altegio sync for %s failed", business.slug)
        business.altegio_error = "Не удалось сохранить расписание из Altegio. Повторим через 10 минут."
        business.altegio_synced_at = now_utc
        session.add(business)
        return False


def run_due_jobs(session: Session, rt: Runtime, business: Business, now_utc: datetime) -> dict:
    """Every due job for one business. Each job is committed on its own as soon as it is done: a job that has
    already sent messages (reminders, broadcasts, released bookings) must keep its marks even if a later job in
    the same round fails, otherwise the next round would send the same messages again."""
    now_local = utc_to_local(now_utc, business.timezone)
    today = now_local.date().isoformat()
    report: dict = {}

    def step(name: str, job) -> None:
        try:
            value = job()
        except Exception:
            session.rollback()
            log.exception("Scheduled job %s failed for %s", name, business.slug)
            return
        if value is not None and value != {} and not (value == 0 and value is not False):
            report[name] = value  # None, {} and 0 mean "nothing to do"; False means "tried and failed"
        session.add(business)
        session.commit()

    def reminders():
        if not (_due(now_local.hour, business.reminder_hour) and business.last_reminder_date != today):
            return None
        report["reminders"] = send_reminders(session, rt, business, now_utc)
        if business.bot_enabled:  # invitations speak for the AI; with it off only bookings are reminded
            report["returns"] = send_return_invites(session, rt, business, now_utc)
            report["reorders"] = reorders.send_due(session, rt, business, now_utc)
        # Marked last: a round cut short (a restart, a failure) goes on at the next tick. What already went out is
        # marked on its own booking as soon as it is sent (db.free), so it is not sent again.
        business.last_reminder_date = today
        return None

    def digest():
        if not (_due(now_local.hour, business.digest_hour) and business.last_digest_date != today):
            return None
        business.last_digest_date = today
        texts = [t for t in [digest_text(session, business, now_utc),
                             trust.week_one_review(session, business, now_utc, rt.settings.public_base_url)] if t]
        if now_local.weekday() == 0:  # Monday: the week in numbers
            weekly = weekly_report_text(session, business, now_utc)
            if weekly:
                texts.append(weekly)
                report["weekly"] = True
        week = first_week_report_text(session, business, now_utc, rt.settings.price_som)
        if week:
            texts.append(week)
            report["first_week"] = True
        holiday = holidays.digest_text(business, now_local.date(), rt.settings.public_base_url)
        if holiday:
            texts.append(holiday)
            report["holiday"] = True
        ending = period_end.notice(session, business, now_utc, rt.settings.public_base_url, rt.settings.price_som)
        if ending:  # first, before the rest of the morning: the AI is about to stop, or has
            texts.insert(0, ending)
            report["period_end"] = True
        if now_local.day == 1:  # the 1st: last month and what it brought
            monthly = monthly_report_text(session, business, now_utc)
            if monthly:
                texts.append(monthly)
                report["monthly"] = True
        report["digest"] = bool(texts) and notify_admins(rt, business, texts, session=session) > 0
        if holiday and report["digest"]:  # delivered: not again for this break. Nobody linked: next morning again
            holidays.mark_hinted(business, now_local.date())
        return None

    def push_crm():
        client = rt.crm(business)
        return crm.push_due(session, client, business, now_utc, rt.settings.public_base_url) if client is not None else None

    def push_business_os():
        client = rt.business_os(business)
        return business_os.push_due(session, client, business, now_utc, rt.settings.public_base_url) if client is not None else None

    if not business.bot_enabled:
        # the AI is off, but the booking page still books (joop/page_booking.py): its bookings are reminded, staff
        # get the morning summary and partners their webhooks; nothing that speaks to customers for the AI
        step("reminders_round", reminders)
        step("digest_round", digest)
        step("webhooks", lambda: api.send_due(session, rt.http, business, now_utc))
        return report
    # first: customers an outage left waiting get their answer before staff are reminded about their requests
    step("answered_after_outage", lambda: recovery.answer_waiting(session, rt, business, now_utc))
    step("reminders_round", reminders)
    step("digest_round", digest)
    step("nudged", lambda: nudges.send(session, rt, business, now_utc))
    step("deposits", lambda: deposits.check_deadlines(session, rt, business, now_utc))
    step("unconfirmed", lambda: confirm.release_unconfirmed(session, rt, business, now_utc))
    step("released_holds", lambda: holds.release_expired(session, rt, business, now_utc))
    step("back_in_stock", lambda: restock.notify_back(session, rt, business, now_utc))
    step("unfinished", lambda: unfinished.send_due(session, rt, business, now_utc))
    step("funnel", lambda: funnel.advance(session, business, now_utc))
    step("broadcast", lambda: broadcasts.send_due(session, rt, business, now_utc))
    step("reviews", lambda: send_review_requests(session, rt, business, now_utc))
    step("crm", push_crm)
    step("business_os", push_business_os)
    step("webhooks", lambda: api.send_due(session, rt.http, business, now_utc))
    step("altegio", lambda: sync_altegio(session, rt, business, now_utc) if altegio.due(business, now_utc) else None)
    step("instagram_token", lambda: refresh_instagram_token(rt, business, now_utc))
    return report


class Scheduler(threading.Thread):
    """Runs due jobs for every active business every `interval` seconds."""

    def __init__(self, rt: Runtime, interval: int) -> None:
        super().__init__(daemon=True, name="joop-scheduler")
        self.rt = rt
        self.interval = interval
        self._stop = threading.Event()

    def tick(self, now_utc: datetime | None = None) -> None:
        try:  # chats whose message in work never came back while others wait behind it
            dispatch.take_over_stuck(self.rt)
        except Exception:
            log.exception("Could not look for stuck chats")
        with new_session() as session:
            ids = session.exec(select(Business.id).where(  # the booking page books with the AI off too
                (Business.bot_enabled == True) | (Business.page_booking == True))).all()  # noqa: E712
        for business_id in ids:
            with new_session() as session:
                business = session.get(Business, business_id)
                try:
                    run_due_jobs(session, self.rt, business, now_utc or utcnow())
                    session.commit()
                except Exception:
                    session.rollback()
                    log.exception("Scheduled jobs failed for business %s", business_id)
        try:  # after the businesses' jobs: a late answer tried just now already asked the model
            now = now_utc or utcnow()
            with new_session() as session:
                down = health.status(session, now).down
            health.probe(self.rt, now, down)  # no database is held while the model is asked
        except Exception:
            log.exception("Could not ask the model whether it answers")
        with new_session() as session:
            try:
                health.maybe_alert(session, self.rt, now_utc or utcnow())
            except Exception:
                log.exception("Founder alert check failed")
        with new_session() as session:  # Monday: the founder's one line a week
            try:
                founder_digest.maybe_send(session, self.rt, now_utc or utcnow())
            except Exception:
                session.rollback()
                log.exception("Founder digest failed")
        with new_session() as session:  # every morning: whom the founder should call today
            try:
                founder_calls.maybe_send(session, self.rt, now_utc or utcnow())
            except Exception:
                session.rollback()
                log.exception("Founder call list failed")
        with new_session() as session:  # a demo server's example companies do not run out of trial or of free times
            try:
                demo_companies.keep_fresh(session, self.rt.settings, now_utc or utcnow())
            except Exception:
                session.rollback()
                log.exception("Example companies were not refreshed")
        try:  # one consistent copy of the database a day (joop/ops.py)
            if ops.backup_due(self.rt.settings, now_utc or utcnow()):
                path = ops.make_backup(self.rt.settings, now_utc or utcnow())
                if path is not None:  # and one copy off the server (joop/offsite.py)
                    offsite.send(self.rt.http, self.rt.settings, path)
        except Exception:
            log.exception("Daily database backup failed")

    def run(self) -> None:  # pragma: no cover - thread loop
        while not self._stop.wait(5):
            self.tick()
            if self._stop.wait(self.interval):
                break

    def stop(self) -> None:
        self._stop.set()
