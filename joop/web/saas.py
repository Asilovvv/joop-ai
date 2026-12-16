"""Self-serve SaaS: sign-up, launch checklist, test chat, billing, and the founder console.

Business side:  /signup -> /panel/setup (checklist) -> /panel/try (chat with the AI) -> /panel/billing
Founder side:   /owner (all businesses, money, actions) and /owner/prospects (sales pipeline with AI drafts)
"""

from __future__ import annotations

import csv
import hmac
import io
import logging
import re
import secrets
import time
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from sqlalchemy import func
from sqlmodel import Session, select

from .. import annual, billing, conflicts, demo_companies, founder_calls, free_plan, health, partners, period_end, pitch, samples, stories
from ..dispatch import admin_link, alert_chats
from ..db import new_session
from ..models import (
    Booking, Business, Conversation, Lead, Message, Order, Partner, PartnerPayout, Payment, Prospect, Service, Slot, Staff,
    Stay, Subscription,
)
from ..niches import all_packs, get_pack, joined, other_kind, picker_packs
from ..presets import create_business
from .. import signup as signup_limit
from ..signup import Refused, register
from .. import page_booking, telegram_setup, try_chat
from ..pricing import empty_usage
from ..stats import not_test, real_conversation, real_messages, test_conversations
from ..timeutil import utc_to_local, utcnow
from .app import _back, _base_url, _business, _check_csrf, _csrf, _flash, _render, _rt, _settings, client_ip, known_entry, login_key, owner_mark, remember_login, templates

log = logging.getLogger(__name__)
router = APIRouter()

TRY_CHAT_ID = try_chat.CHAT_ID
TRY_DAILY_LIMIT = try_chat.DAILY_LIMIT  # read per request, so tests can lower it
PROSPECT_STATUSES = {
    "new": "Новый",
    "contacted": "Написали",
    "replied": "Ответил",
    "demo": "Демо",
    "trial": "Пробный",
    "paid": "Платит",
    "lost": "Отказ",
}

_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i",
    "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "ң": "ng", "о": "o", "ө": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ү": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
})


def slugify(name: str) -> str:
    """Latin login from a business name: "Ак-Тиш Дент" -> "ak-tish-dent"."""
    s = re.sub(r"[^a-z0-9]+", "-", name.lower().translate(_TRANSLIT)).strip("-")
    return (s[:30].strip("-") or "biz")


def unique_slug(session: Session, name: str) -> str:
    base = slugify(name)
    if base.startswith("site-demo"):
        base = "c-" + base  # reserved for the live demo on the site (joop/web/demo.py)
    slug, n = base, 2
    while session.exec(select(Business.id).where(Business.slug == slug)).first() is not None:
        slug, n = f"{base}-{n}", n + 1
    return slug


# --- sign-up --------------------------------------------------------------------------------------


@router.get("/signup")
def signup_form(request: Request):
    if not _settings(request).signup_enabled:
        raise HTTPException(status_code=404)
    ref = request.query_params.get("ref", "")
    if ref:
        with new_session() as s:
            if partners.find_active(s, ref):
                request.session["ref"] = ref.strip().lower()
    packs = picker_packs()
    chosen = request.query_params.get("niche", "")
    return _render(request, "signup.html", "signup", None, packs=packs, trial_days=_settings(request).trial_days,
                   chosen=chosen if chosen in packs else "dental")


@router.post("/signup")
def signup(
    request: Request,
    name: str = Form(""),
    niche: str = Form("other"),
    other_asked: str = Form(""),  # the form showed the three questions: an unticked box is an answer «нет»
    other_time: str = Form(""),
    other_goods: str = Form(""),
    other_delivery: str = Form(""),
    contact_name: str = Form(""),
    phone: str = Form(""),
    password: str = Form(""),
    website: str = Form(""),  # honeypot: people do not see it, bots fill it
    csrf: str = Form(""),
):
    settings = _settings(request)
    if not settings.signup_enabled:
        raise HTTPException(status_code=404)
    _check_csrf(request, csrf)
    if website:
        return _back("/signup")
    last = request.session.get("signup_at", 0)
    if time.time() - float(last or 0) < 30:
        _flash(request, "Подождите полминуты перед повторной регистрацией.", "error")
        return _back("/signup")
    address, taken_at = client_ip(request), time.time()
    if not signup_limit.reserve(address, taken_at):  # the half-minute above lives in a cookie; this one does not
        _flash(request, signup_limit.TOO_MANY, "error")
        return _back("/signup")
    if niche == "other" and other_asked:  # no niche of their own: three answers say what the panel and the AI are for
        niche = other_kind(bool(other_time), bool(other_goods), bool(other_delivery))
    name, phone = name.strip()[:120], phone.strip()[:40]
    now = utcnow()
    source = ("signup-ai" if request.session.get("from_ai")  # came through a free business's AI signature
              else "signup-demo" if request.session.get("demo_tried") else "signup")  # wrote to the live demo first
    with new_session() as s:
        try:
            business = register(s, slug=unique_slug(s, name), name=name, niche=niche, phone=phone, password=password,
                                trial_days=settings.trial_days, now=now, contact_name=contact_name, source=source,
                                ref=request.session.get("ref", ""))
            s.commit()  # inside: a failed save made no company either
        except Refused as refused:
            signup_limit.give_back(address, taken_at)  # a refused form is not a sign-up
            _flash(request, str(refused), "error")
            return _back("/signup")
        except Exception:
            signup_limit.give_back(address, taken_at)
            raise
        bid, slug, mark = business.id, business.slug, owner_mark(business)
        entry = known_entry(login_key(business, slug, ""), business, None)
    request.session.clear()
    request.session["bid"] = bid
    request.session["opw"] = mark
    request.session["signup_at"] = time.time()
    _flash(request, f"Готово! Ваш логин: {slug} — или телефон {phone}. Мы заполнили пример прайса — замените его своими данными.")
    response = _back("/panel/setup")
    remember_login(request, response, entry)  # this browser is the owner's: guessing elsewhere cannot lock it out
    return response


# --- launch checklist -------------------------------------------------------------------------------


def checklist(s: Session, b: Business, now) -> list[dict[str, Any]]:
    services = s.exec(select(func.count()).select_from(Service).where(Service.business_id == b.id)).one()
    tested = s.exec(
        select(func.count()).select_from(Conversation).where(Conversation.id.in_(test_conversations(b.id)))
    ).one()
    real = s.exec(
        select(func.count()).select_from(Conversation).where(Conversation.business_id == b.id, real_conversation())
    ).one() + s.exec(  # a customer who booked on the page, without a chat, is a real one too; staff booking there is not
        select(func.count()).select_from(Booking).where(Booking.business_id == b.id, Booking.source == page_booking.SOURCE,
                                                        Booking.by_staff == False, not_test(Booking, b.id))  # noqa: E712
    ).one()
    channel = bool(b.telegram_bot_token or (b.wa_phone_number_id and b.wa_access_token) or (b.ig_account_id and b.ig_access_token))
    sub = billing.get_subscription(s, b.id)
    code = billing.state(sub, now).code if sub else ""
    paid, free = code == "active", code == "free"
    example = samples.left(s, b).services
    on_altegio = bool(b.altegio_location_id)
    if on_altegio:  # the price list is Altegio's: what the sync brought counts (not what was removed there since);
        # typed rows are switched off by it
        services = s.exec(select(func.count()).select_from(Service).where(Service.business_id == b.id,
                                                                          Service.external_id != "",
                                                                          Service.available == True)).one()  # noqa: E712
        example = []
    pack = get_pack(b.niche)
    label = pack.catalog_label
    act = ("забронируйте зал на дату" if pack.by_day else "забронируйте машину" if pack.rental
           else "забронируйте юрту" if pack.stay_kind == "yurt" else "забронируйте номер" if pack.has("stay")
           else "закажите" if pack.has("order") and not pack.has("booking")
           else "оставьте заявку" if not pack.has("booking") else "запишитесь")
    missing = [w for w, v in (("адрес", b.address), ("телефон", b.phone), ("часы работы", b.hours_text)) if not v]
    if samples.hours_are_example(b):  # copied from the example at sign-up: confirm or change
        missing.append(f"часы работы (сейчас из примера: {b.hours_text})")
    example_contacts = samples.example_contacts(b)  # hidden from customers until the owner writes their own
    missing += [f"{word} (сейчас из примера: {getattr(b, field)})"
                for field, word in (("address", "адрес"), ("phone", "телефон")) if field in example_contacts]
    example_terms = samples.example_terms(b)  # not told to customers and not applied to their orders until then
    if "booking_policy" in example_terms:
        missing.append(f"{pack.policy_word} (сейчас из примера: {b.booking_policy})")
    if "order" in example_terms:
        terms = [f"{word} {value} сом" for word, value in (("минимальный заказ", b.min_order), ("доставка", b.delivery_fee),
                                                          ("бесплатная доставка от", b.free_delivery_from)) if value]
        missing.append(f"условия заказа (сейчас из примера: {', '.join(terms)})")
    bot = f"https://t.me/{b.telegram_bot_username}" if b.telegram_bot_token and b.telegram_bot_username else ""
    people = _people_steps(s, b, pack, now)
    # the same facts as fields, for the owner's app to say them in Kyrgyz (joop/checklist_ky.py)
    empty = [field for field, value in (("address", b.address), ("phone", b.phone), ("hours", b.hours_text)) if not value]
    from_example = ((["hours"] if samples.hours_are_example(b) else [])
                    + [field for field in ("address", "phone") if field in example_contacts]
                    + (["policy"] if "booking_policy" in example_terms else []) + (["order"] if "order" in example_terms else []))
    return [
        {"done": not missing, "title": "Контакты и часы работы", "href": "/panel/settings", "key": "contacts",
         "empty": empty, "from_example": from_example,
         "hint": ("Осталось указать: " + ", ".join(missing) + ". " if missing else "")
                 + "ИИ отвечает только тем, что здесь написано."},
        {"done": services > 0 and not example, "count": services, "example_count": len(example), "altegio": on_altegio,
         "title": f"{label}: {services}" + (f", из них пример: {len(example)}" if example else ""), "key": "prices",
         # before the first sync there is nothing to replace: the price list comes with «Обновить сейчас» in «Каналах»
         "href": "/panel/channels#altegio" if on_altegio and not services else "/panel/services",
         **({"action": "Загрузить прайс из Altegio"} if on_altegio and not services else {}),
         # what is true of these prices: the sign-up example's are hidden from customers; one's own are what the AI says
         "hint": ("Прайс приходит из Altegio: услуги и цены меняйте там — Joop подхватит изменения сам." if services else
                  "Прайс приходит из Altegio и ещё не загружен: нажмите «Обновить сейчас» в «Каналах».") if on_altegio else
                 "Мы добавили пример, чтобы тестовый чат отвечал сразу. Настоящим клиентам ИИ его не называет: замените"
                 " цены и названия на свои — кыргызские по желанию." if example else
                 "ИИ называет клиентам цены только отсюда. Цена изменилась — поменяйте её здесь, и ИИ сразу ответит по-новому."
                 if services else "ИИ называет клиентам цены только отсюда: добавьте свои — кыргызские названия по желанию."},
        *people,
        {"done": tested > 0, "title": "Проверьте ИИ в тестовом чате", "href": "/panel/try", "key": "try",
         "hint": f"Напишите как клиент: по-русски и по-кыргызски, спросите цену, {act}."},
        {"done": channel, "title": "Подключите Telegram-бота", "href": "#telegram", "key": "telegram",
         "hint": "Одно действие: вставьте токен от @BotFather ниже. WhatsApp и Instagram — в разделе «Каналы»."},
        {"done": bool(alert_chats(b)), "title": "Получайте заявки в Telegram", "key": "admin",
         "href": admin_link(b) or "/panel/settings", "external": bool(admin_link(b)),
         # what this business gets, as the bot says it once linked (joop/agent/engine.py): a shop's orders, a hotel's stays
         "hint": f"Нажмите — откроется ваш бот; нажмите в нём «Start», и новые {joined(pack.results('nom', leads=True))} "
                 "будут приходить вам." if admin_link(b) else "Сначала подключите бота: потом здесь будет кнопка, которая привяжет ваш Telegram."},
        {"done": real > 0, "title": "Первый настоящий клиент", "key": "real",
         "href": "/panel/cards" if pack.comes_to_client else "/panel/card",  # no counter: the QR goes on business cards
         **({"action": "Визитки с QR-кодом"} if pack.comes_to_client else {}),
         "hint": (f"Ссылка на бота: {bot.removeprefix('https://')} — поставьте её в шапку Instagram и в 2ГИС. " if bot else "")
                 + ("Наклейка с QR-кодом на машине и визитке — самый быстрый первый клиент." if pack.comes_to_client
                    else "Табличка с QR-кодом на стойке — самый быстрый первый клиент.")},
        {"done": paid or free, "free": free, "title": f"Бесплатный тариф: одна строка в «{pack.resource_label}», без срока" if free else "Оплата", "href": "/panel/billing", "key": "pay",
         "hint": f"Вторая строка в «{pack.resource_label}» и ответы без подписи Joop — на платном тарифе." if free else "После пробного периода ИИ работает по подписке."},
    ]


def _people_steps(s: Session, b: Business, pack, now) -> list[dict[str, Any]]:
    """For a business that books people's time: its own people instead of the sign-up example, and free times of them.

    Without these the launch looked finished while real customers could not book at all: the example's people are
    hidden from customers (joop/samples.py), and their free times with them."""
    if not (pack.has("booking") or pack.has("request") or pack.has("stay")):
        return []
    example = samples.example_staff_ids(s, b)
    active = s.exec(select(Staff.id).where(Staff.business_id == b.id, Staff.active == True)).all()  # noqa: E712
    own = [x for x in active if x not in example]
    label, booking = pack.resource_label, pack.has("booking")
    if pack.has("stay"):  # rooms, halls, cars: the example ones are not offered to guests either (stays.book)
        return [{"done": bool(own) and not example, "key": "rooms", "href": "/panel/staff", "count": len(active),
                 "example_count": len(example),
                 "title": f"{label}: {len(active)}" + (f", из них пример: {len(example)}" if example else ""),
                 "hint": "Это пример из вашей сферы: настоящим клиентам ИИ его не предлагает и не бронирует. "
                         "Впишите свои — название, вместимость и сколько таких." if example
                         else "Впишите то, что бронируют клиенты."}]
    # Without bookings (a flower shop, a repair shop taking requests) customers come to no one's time: own people are
    # optional there, only the example must go. With bookings there is nobody to book without them.
    done = (bool(own) if booking else True) and not example
    steps = [{"done": done, "key": "staff", "href": "/panel/staff", "count": len(active), "example_count": len(example),
              "title": f"{label}: {len(active)}" + (f", из них пример: {len(example)}" if example else ""),
              "hint": "Это пример из вашей сферы: настоящим клиентам ИИ этих людей не называет"
                      + (" и к ним не записывает. " if booking else ". ")
                      + "Впишите своих — имя и чем занимается" + ("." if booking else " — или просто уберите пример.")
                      if example else "Впишите тех, к кому записываются клиенты." if booking
                      else "Своих людей можно вписать, если клиенты спрашивают о них по имени."}]
    if pack.has("booking"):
        now_local = utc_to_local(now, b.timezone)
        free = s.exec(select(func.count()).select_from(Slot).where(
            Slot.business_id == b.id, Slot.status == "free", Slot.start > now_local,
            Slot.staff_id.in_(own or [0]))).one()
        steps.append({"done": free > 0, "key": "slots", "href": "/panel/slots", "count": free, "title": "Свободные окна для записи",
                      "hint": "ИИ записывает клиентов только в свободные окна ваших людей: откройте их время на ближайшие дни "
                              "в разделе «Окна для записи»." if not free else f"Свободных окон впереди: {free}."})
    return steps


@router.get("/panel/setup")
def setup_page(request: Request):
    now = utcnow()
    with new_session() as s:
        b = _business(s, request)
        items = checklist(s, b, now)
        sub = billing.get_subscription(s, b.id)
        st = billing.state(sub, now) if sub else None
        clashes = conflicts.find(s, b)
    done = sum(1 for i in items if i["done"])
    return _render(request, "setup.html", "setup", b, items=items, done=done, total=len(items), sub_state=st, next=next_step(items),
                   conflicts=clashes)


NEXT_ACTION = {"contacts": "Заполнить контакты", "prices": "Заменить пример на свои цены", "staff": "Вписать своих людей", "rooms": "Заменить пример своим",
               "slots": "Открыть окна для записи", "try": "Открыть тестовый чат",
               "telegram": "Подключить бота", "admin": "Подключить уведомления", "real": "Табличка с QR-кодом", "pay": "Выбрать тариф"}



def next_step(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one thing to do now. The test chat comes first: with the sign-up example it works in a minute, and seeing
    the AI answer is what makes an owner fill in the rest."""
    undone = [i for i in items if not i["done"]]
    if not undone:
        return None
    pick = next((i for i in undone if i["key"] == "try"), undone[0])
    return {**pick, "action": pick.get("action") or NEXT_ACTION.get(pick["key"], "Открыть")}


TELEGRAM_BACK = ("/panel/setup", "/panel/channels")  # where the Telegram form may send the owner back


@router.post("/panel/setup/telegram")
def setup_telegram(request: Request, token: str = Form(""), csrf: str = Form(""), back: str = Form("")):
    """One step: paste the BotFather token -> token checked, saved, webhook set. Used by the launch checklist and by
    «Каналы» (back=/panel/channels): the only way a bot token gets saved, so an unchecked token never shows as connected."""
    _check_csrf(request, csrf)
    page = back if back in TELEGRAM_BACK else "/panel/setup"
    with new_session() as s:
        done = telegram_setup.connect(s, _rt(request), _settings(request), _business(s, request), token)
    for text, kind in done.notes:
        _flash(request, text, kind)
    return _back(page if done.ok else page + "#telegram")


# --- test chat in the panel ------------------------------------------------------------------------------


@router.get("/panel/try")
def try_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        messages = try_chat.messages(s, b)
    return _render(request, "try.html", "try", b, messages=messages)


@router.post("/panel/try")
async def try_send(request: Request):
    form = await request.form()
    return await run_in_threadpool(_try_send, request, form)  # the model call takes seconds: off the event loop


def _try_send(request: Request, form):
    _check_csrf(request, str(form.get("csrf", "")))
    # the example chips submit with their own «text» beside the (empty) box, and the browser puts the pressed
    # button's value first: take whichever is filled (a file field of that name is not a message)
    text = next((v for v in form.getlist("text") if isinstance(v, str) and v.strip()), "")
    if not text:
        return _back("/panel/try")
    with new_session() as s:
        business_id = _business(s, request).id
    sent = try_chat.send(_rt(request), business_id, text, _base_url(request), limit=TRY_DAILY_LIMIT)
    for note, kind in sent.notes:
        _flash(request, note, kind)
    return _back("/panel/try#end")


@router.post("/panel/try/reset")
def try_reset(request: Request, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        undone = try_chat.reset(s, _rt(request), _business(s, request))
    if undone.total:
        _flash(request, f"Из теста отменено: {undone.words()}.")
    return _back("/panel/try")


# --- billing (business side) ---------------------------------------------------------------------------


@router.get("/panel/billing")
def billing_page(request: Request):
    settings = _settings(request)
    now = utcnow()
    with new_session() as s:
        b = _business(s, request)
        sub = billing.get_subscription(s, b.id)
        payments = s.exec(select(Payment).where(Payment.business_id == b.id).order_by(Payment.id.desc())).all()[:12]
        solo = free_plan.eligible(s, b.id)
        brought = free_plan.clicks(s, b.id, now - timedelta(days=30))
    return _render(
        request, "billing.html", "billing", b, brought=brought,
        sub=sub, st=billing.state(sub, now) if sub else None, price=billing.price_for(sub, settings.price_som),
        payments=payments, card=bool(settings.freedompay_merchant_id and settings.freedompay_secret_key),
        instructions=settings.billing_instructions, free=free_plan.is_free(sub), solo=solo,
    )


@router.post("/panel/billing/free")
def billing_free(request: Request, csrf: str = Form("")):
    """A solo master takes the free plan: the AI works for nothing and signs its replies with Joop."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        sub = billing.get_subscription(s, b.id)
        if sub is None:
            raise HTTPException(status_code=404)
        if not free_plan.eligible(s, b.id):
            _flash(request, free_plan.too_many(b.niche), "error")
            return _back("/panel/billing")
        if billing.state(sub, utcnow()).code == "active":
            _flash(request, "Сначала доработает оплаченный период: перейти на бесплатный тариф можно после него.", "error")
            return _back("/panel/billing")
        free_plan.switch(sub)
        s.add(sub)
        s.commit()
    _flash(request, "Вы на бесплатном тарифе: ИИ отвечает как раньше и подписывается «Joop AI» в первом сообщении и при записи.")
    return _back("/panel/billing")


@router.post("/panel/billing/cancel")
def billing_cancel(request: Request, reason: str = Form(""), csrf: str = Form("")):
    """One click, no call: the AI works to the end of the paid period or the trial, then stops."""
    _check_csrf(request, csrf)
    now = utcnow()
    with new_session() as s:
        b = _business(s, request)
        sub = billing.get_subscription(s, b.id)
        if sub is None:
            raise HTTPException(status_code=404)
        if free_plan.is_free(sub):
            _flash(request, "На бесплатном тарифе нечего отменять: платежей нет, ИИ работает без срока.", "error")
            return _back("/panel/billing")
        billing.cancel(sub, now, reason)
        s.add(sub)
        s.commit()
        st = billing.state(sub, now)
        end = sub.paid_until or sub.trial_ends_at
        when = f" до {utc_to_local(end, b.timezone):%d.%m}" if st.active and end else ""
        name, phone = b.name, sub.contact_phone or b.phone
    _flash(request, f"Подписка отменена. ИИ продолжит отвечать{when}, потом остановится. Передумаете — нажмите «Возобновить».")
    try:  # the founder hears it at once: a cancellation is the signal to call
        health.tell_founder(_rt(request), f"Joop AI: «{name}» отменил подписку{(' — ' + reason.strip()[:200]) if reason.strip() else ''}. "
                                          f"Телефон: {phone or 'нет'}.")
    except Exception:
        log.exception("Founder note about a cancellation failed")
    return _back("/panel/billing")


@router.post("/panel/billing/resume")
def billing_resume(request: Request, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        sub = billing.get_subscription(s, b.id)
        if sub is None:
            raise HTTPException(status_code=404)
        billing.resume(sub)
        s.add(sub)
        s.commit()
    _flash(request, "Подписка возобновлена.")
    return _back("/panel/billing")


@router.post("/panel/billing/pay")
def billing_pay(request: Request, method: str = Form("card"), csrf: str = Form("")):
    _check_csrf(request, csrf)
    settings = _settings(request)
    with new_session() as s:
        b = _business(s, request)
        sub = billing.get_subscription(s, b.id)
        price = billing.price_for(sub, settings.price_som)
        if price <= 0:
            _flash(request, "Цена ещё не назначена. Напишите нам — подключим вручную.", "error")
            return _back("/panel/billing")
        card = method == "card" and settings.freedompay_merchant_id and settings.freedompay_secret_key
        if not card:
            waiting = billing.pending_transfer(s, b.id, utcnow())
            if waiting:  # a second click: the same request, and the founder is not told twice
                _flash(request, f"Заявка на оплату №{waiting.id} уже создана. Оплатите по реквизитам ниже — подписка "
                                "продлится после подтверждения.")
                return _back("/panel/billing")
        payment = Payment(business_id=b.id, amount_som=price, method="freedompay" if card else "manual")
        s.add(payment)
        s.commit()
        transfer = None if card else (payment.id, b.name, b.slug)
        if transfer:
            _flash(request, f"Заявка на оплату №{payment.id} создана. Оплатите по реквизитам ниже — подписка продлится после подтверждения.")
        else:
            base = settings.public_base_url
            params = billing.fp_init_params(
                merchant_id=settings.freedompay_merchant_id, secret_key=settings.freedompay_secret_key, payment=payment,
                description=f"Joop AI, подписка 30 дней: {b.name}"[:250], currency=settings.freedompay_currency,
                result_url=f"{base}/billing/freedompay/result", success_url=f"{base}/panel/billing?paid=1",
                failure_url=f"{base}/panel/billing?failed=1", testing=settings.freedompay_testing,
            )
    if transfer:  # the founder confirms transfers by hand: he hears of one now, not when he next opens the console
        pid, name, slug = transfer
        console = f"{settings.public_base_url.rstrip('/')}/owner" if settings.public_base_url else "консоль /owner"
        health.tell_founder(_rt(request), f"Joop AI: заявка на оплату переводом №{pid} — «{name}» ({slug}), {price} сом. "
                                          f"Проверьте поступление и подтвердите: {console}")
        return _back("/panel/billing")
    try:
        r = _rt(request).http.post(f"{settings.freedompay_api_base}/init_payment.php", data=params)
        data = billing.fp_parse_response(r.text)
    except Exception:
        log.exception("FreedomPay init failed")
        data = {}
    if data.get("pg_status") != "ok" or not data.get("pg_redirect_url"):
        _flash(request, "Платёжная система не ответила. Попробуйте позже или оплатите переводом.", "error")
        return _back("/panel/billing")
    with new_session() as s:
        p = s.get(Payment, payment.id)
        p.provider_payment_id = data.get("pg_payment_id", "")
        s.add(p)
        s.commit()
    return RedirectResponse(data["pg_redirect_url"], status_code=303)


@router.post("/billing/freedompay/result")
async def freedompay_result(request: Request):
    """FreedomPay calls this after a card payment. Signed with the store's secret key."""
    settings = _settings(request)
    if not settings.freedompay_secret_key:
        raise HTTPException(status_code=404)
    params = {k: str(v) for k, v in (await request.form()).items()}
    return await run_in_threadpool(_freedompay_result, request, settings, params)


def _freedompay_result(request: Request, settings, params: dict):
    """In a worker thread: it writes to the database, and a write waits while another holds SQLite's lock. On the event
    loop that wait froze every request (tests/test_event_loop.py)."""
    script = "result"
    if not billing.fp_verify(script, params, settings.freedompay_secret_key):
        log.warning("FreedomPay callback with a bad signature")
        raise HTTPException(status_code=403)
    status, text, paid = "ok", "Принято", None
    with new_session() as s:
        payment = s.get(Payment, int(params.get("pg_order_id", "0") or 0)) if params.get("pg_order_id", "").isdigit() else None
        if payment is None:
            status, text = "error", "Неизвестный заказ"
        elif params.get("pg_result") == "1":
            if str(payment.amount_som) not in {params.get("pg_amount", ""), params.get("pg_amount", "").split(".")[0]}:
                status, text = "error", "Сумма не совпадает"
            else:
                payment.provider_payment_id = params.get("pg_payment_id", payment.provider_payment_id)
                if payment.status != "paid":  # FreedomPay repeats its callbacks: the owner hears of a payment once
                    paid = (payment.business_id, payment.id)
                billing.mark_paid(s, payment, utcnow())
        else:
            if payment.status == "pending":
                payment.status = "failed"
                s.add(payment)
        s.commit()
    body = billing.fp_reply(script, status, text, settings.freedompay_secret_key)
    # the owner's note goes after FreedomPay has its answer: a slow Telegram must not hold the bank's callback
    told = BackgroundTask(period_end.tell_paid, _rt(request), *paid) if paid else None
    return Response(body, media_type="application/xml", background=told)


# --- founder console ----------------------------------------------------------------------------------


class OwnerRequired(Exception):
    pass


def _owner(request: Request) -> None:
    if not _settings(request).owner_password or request.session.get("owner") is not True:
        raise OwnerRequired


def _owner_render(request: Request, template: str, **ctx: Any):
    ctx.update(request=request, csrf=_csrf(request), flashes=request.session.pop("flash", []), business=None)
    return templates.TemplateResponse(request, template, ctx)


@router.get("/owner/login")
def owner_login_form(request: Request):
    if not _settings(request).owner_password:
        raise HTTPException(status_code=404)
    return _owner_render(request, "owner_login.html")


@router.post("/owner/login")
def owner_login(request: Request, password: str = Form(""), csrf: str = Form("")):
    expected = _settings(request).owner_password
    if not expected:
        raise HTTPException(status_code=404)
    _check_csrf(request, csrf)
    from .app import record_failure, throttled  # counted in memory, not in the cookie a guesser can drop

    now = time.time()
    if throttled("owner!", request, now):
        _flash(request, "Слишком много попыток. Подождите 15 минут.", "error")
        return _back("/owner/login")
    if not hmac.compare_digest(password.encode(), expected.encode()):
        record_failure("owner!", request, now)
        _flash(request, "Неверный пароль.", "error")
        return _back("/owner/login")
    request.session.clear()
    request.session["owner"] = True
    return _back("/owner")


@router.post("/owner/logout")
def owner_logout(request: Request, csrf: str = Form("")):
    _check_csrf(request, csrf)
    request.session.clear()
    return _back("/owner/login")


RESULT_LEADS = ("request", "lead")


def _counts(s: Session, model: Any, since, *where) -> dict[int, int]:
    rows = s.exec(select(model.business_id, func.count()).where(model.created_at >= since, *where)
                  .group_by(model.business_id)).all()
    return {bid: n for bid, n in rows}


def by_niche(rows: list[dict]) -> list[dict]:
    """The founder's companies by what they do: how many cafés, clinics, shops; how many of them pay or try, and what
    the AI brought them in 30 days. The largest group first."""
    groups: dict[str, dict] = {}
    for r in rows:
        g = groups.setdefault(r["b"].niche, {"key": r["b"].niche, "label": r["pack"], "companies": 0, "paying": 0,
                                             "trial": 0, "msgs": 0, "results": 0})
        g["companies"] += 1
        g["paying"] += bool(r["st"] and r["st"].code == "active" and not r["example"])  # an example never pays
        g["trial"] += bool(r["st"] and r["st"].code == "trial")
        g["msgs"] += r["msgs"]
        g["results"] += r["results"]
    return sorted(groups.values(), key=lambda g: (-g["companies"], g["label"]))


@router.get("/owner")
def owner_home(request: Request, niche: str = ""):
    _owner(request)
    settings = _settings(request)
    now = utcnow()
    since = now - timedelta(days=30)
    with new_session() as s:
        businesses = s.exec(select(Business).where(Business.slug.not_like("site-demo-%")).order_by(Business.id.desc())).all()
        subs = {x.business_id: x for x in s.exec(select(Subscription)).all()}
        # What customers wrote and got: the test chats are left out, as from every number (joop/stats.py), and a
        # hotel's, a car hire's or a hall's stays are results too (the AI's or staff's bookings of a room, car or hall)
        msgs = _counts(s, Message, since, real_messages())
        bookings = _counts(s, Booking, since, not_test(Booking))
        # a request or a qualified lead is a result, as in the owner's own numbers (stats.activity); a question the
        # model failed on, a handoff, a file or the day's limit is not: a salon whose model failed 3 times showed «3 / 3»
        leads = _counts(s, Lead, since, not_test(Lead), Lead.kind.in_(RESULT_LEADS))
        orders = _counts(s, Order, since, not_test(Order))
        stays = _counts(s, Stay, since, not_test(Stay))
        cost_rows = s.exec(
            select(Message.business_id, func.coalesce(func.sum(Message.cost_usd), 0.0)).where(Message.created_at >= since).group_by(Message.business_id)
        ).all()
        cost = {bid: float(c) for bid, c in cost_rows}
        pending = s.exec(select(Payment).where(Payment.status == "pending").order_by(Payment.id.desc())).all()
        # A demo server's example companies are never revenue, even with «Оплатил» pressed to show the button.
        example_ids = demo_companies.ids(s)
        paid30 = s.exec(select(func.coalesce(func.sum(Payment.amount_som), 0)).where(
            Payment.status == "paid", Payment.paid_at >= since, Payment.business_id.not_in(example_ids or [0]))).one()
        mrr = sum(billing.price_for(x, settings.price_som) for x in subs.values()
                  if x.business_id not in example_ids and billing.state(x, now).code == "active")  # billing.mrr without them
    rows = []
    counts = {"trial": 0, "active": 0, "free": 0, "grace": 0, "expired": 0, "suspended": 0, "none": 0}
    for b in businesses:
        sub = subs.get(b.id)
        st = billing.state(sub, now) if sub else None
        if b.id not in example_ids:  # the header counts the founder's customers; examples are listed below, marked
            counts[st.code if st else "none"] += 1
        rows.append({
            "b": b, "sub": sub, "st": st, "pack": get_pack(b.niche).label,
            "msgs": msgs.get(b.id, 0),
            "results": bookings.get(b.id, 0) + leads.get(b.id, 0) + orders.get(b.id, 0) + stays.get(b.id, 0),
            "cost": cost.get(b.id, 0.0), "price": billing.price_for(sub, settings.price_som),
            "example": demo_companies.is_example(sub),
        })
    names = {b.id: b.name for b in businesses}
    niches = by_niche(rows)  # of all companies; the list below may show one of them
    examples = sum(r["example"] for r in rows)  # a demo server's own companies (joop/demo_companies.py)
    demo_bot = next((r["b"] for r in rows if r["example"] and r["b"].telegram_bot_token and r["b"].telegram_bot_username), None)
    shown = niche if any(g["key"] == niche for g in niches) else ""
    if shown:
        rows = [r for r in rows if r["b"].niche == shown]
    from .. import health
    from .demo import funnel, recent_questions

    with new_session() as s:
        site = funnel(s, since)
        asked = recent_questions(s, since)
        ai = health.status(s, now)
        year = [(c, annual.offer_text(s, c, now)) for c in annual.candidates(s, now, settings.price_som, settings.annual_months)]
        calls = founder_calls.calls(s, now)
    return _owner_render(request, "owner.html", rows=rows, counts=counts, mrr=mrr, paid30=paid30, pending=pending, year=year,
                         calls=calls, niches=niches, shown=shown, companies=len(businesses), examples=examples,
                         demo_bot=demo_bot,
                         annual_months=settings.annual_months,
                         names=names, price=settings.price_som, trial_days=settings.trial_days,
                         total_cost=sum(cost.values()), site=site, asked=asked, ai=ai, check_hint=health.check_hint(),
                         alerts_on=bool(settings.founder_bot_token and settings.founder_chat_id))


@router.post("/owner/business/{bid}")
def owner_business_action(
    request: Request, bid: int, action: str = Form(""), days: int = Form(0), price: int = Form(0), note: str = Form(""),
    csrf: str = Form(""),
):
    _owner(request)
    _check_csrf(request, csrf)
    settings = _settings(request)
    now = utcnow()
    paid = None
    with new_session() as s:
        b = s.get(Business, bid)
        if b is None:
            raise HTTPException(status_code=404)
        sub = billing.get_subscription(s, bid) or Subscription(business_id=bid, source="owner", status="trial", trial_ends_at=now)
        if action == "extend":
            base = sub.trial_ends_at if sub.trial_ends_at and sub.trial_ends_at > now else now
            sub.trial_ends_at = base + timedelta(days=max(1, min(days or 7, 90)))
            if not (sub.status == "active" and sub.paid_until and sub.paid_until > now):
                sub.status = "trial"  # a lapsed paid business too: an «active» one never reads its trial date
            msg = f"{b.name}: пробный период до {sub.trial_ends_at:%d.%m.%Y}."
        elif action in ("paid", "paid_year"):
            amount = billing.price_for(sub, settings.price_som)
            if amount <= 0:
                _flash(request, "Сначала задайте цену.", "error")
                return _back("/owner")
            if action == "paid_year":  # the year offer accepted: a year for ANNUAL_MONTHS months' price
                if settings.annual_months <= 0:
                    _flash(request, "Годовая цена не задана (ANNUAL_MONTHS).", "error")
                    return _back("/owner")
                amount *= settings.annual_months
            s.add(sub)
            s.flush()
            pay = Payment(business_id=bid, amount_som=amount, method="manual", period_days=annual.YEAR_DAYS if action == "paid_year" else 30)
            s.add(pay)
            s.flush()
            billing.mark_paid(s, pay, now)
            paid = (bid, pay.id)
            msg = f"{b.name}: оплата {amount} сом отмечена, оплачено до {sub.paid_until:%d.%m.%Y}."
        elif action == "year_offered":
            sub.year_offered_at = now
            msg = f"{b.name}: предложение на год отмечено как отправленное."
        elif action == "suspend":
            sub.status = "suspended"
            msg = f"{b.name}: ИИ приостановлен."
        elif action == "resume":
            sub.status = "active" if sub.paid_until and sub.paid_until > now else "trial"
            msg = f"{b.name}: ИИ снова работает."
        elif action == "price":
            sub.price_som = max(0, price)
            msg = f"{b.name}: цена {sub.price_som or settings.price_som} сом в месяц."
        elif action == "note":
            sub.note = note.strip()[:500]
            msg = "Заметка сохранена."
        elif action == "login":
            request.session["bid"] = bid  # the founder opens the business's panel to help with setup
            request.session["opw"] = owner_mark(b)
            return _back("/panel/setup")
        else:
            raise HTTPException(status_code=400)
        s.add(sub)
        s.commit()
    if paid:
        period_end.tell_paid(_rt(request), *paid)
    _flash(request, msg)
    return _back("/owner")


@router.post("/owner/payment/{pid}")
def owner_payment_action(request: Request, pid: int, action: str = Form(""), csrf: str = Form("")):
    _owner(request)
    _check_csrf(request, csrf)
    with new_session() as s:
        p = s.get(Payment, pid)
        if p is None:
            raise HTTPException(status_code=404)
        confirmed = action == "confirm" and p.status != "paid"
        if action == "confirm":
            billing.mark_paid(s, p, utcnow())
            _flash(request, f"Оплата №{p.id} подтверждена.")
        elif action == "reject":
            p.status = "failed"
            s.add(p)
            _flash(request, f"Оплата №{p.id} отклонена.")
        s.commit()
        who = p.business_id
    if confirmed:
        period_end.tell_paid(_rt(request), who, pid)
    return _back("/owner")


# --- sales pipeline ---------------------------------------------------------------------------------------

SALES_WRITER = """You write the first message from Bektur, founder of Joop AI, to a small business in Kyrgyzstan.
Joop AI is an AI administrator: it answers customers in Telegram, WhatsApp and Instagram 24/7 in Kyrgyz and
Russian, takes bookings and orders from the business's own price list, and passes complaints to a human.
Rules:
- Language: {language}. Kyrgyz must be natural Kyrgyz in Cyrillic; Russian plain and polite.
- 3-5 short sentences, like a real person writing in WhatsApp. No markdown, no emoji, no exclamation spam.
- Open with one specific detail about this business from the notes, if there is one. Never invent facts,
  numbers, reviews or results. Do not promise anything that is not in the description above.
- One concrete benefit for this kind of business ({niche}), for example answers at night or on weekends.
- Offer a free {trial_days}-day trial set up by the founder, and end with one easy question.
- Mention that they can try a demo bot first if a demo link is given.
Output only the message text."""

SITE_OFFER_WRITER = """You write the first message from Bektur of Joop Studio to a small business in Kyrgyzstan
that may not have a website. Joop Studio makes a one-page website, an online menu or price list, or slides in 1-2 days
from what the owner sends, and can add a booking button handled by the Joop AI administrator.
Rules:
- Language: {language}. Kyrgyz must be natural Kyrgyz in Cyrillic; Russian plain and polite.
- 3-5 short sentences, like a real person writing in WhatsApp. No markdown, no emoji.
- Open with one specific detail from the notes, if there is one. Never invent facts, prices, numbers or results,
  and do not claim they have no website unless the notes say so.
- One concrete benefit for this kind of business ({niche}), e.g. customers find prices and address without calling.
- Offer to send a free draft first, and end with one easy question.
Output only the message text."""


def draft_message(llm: Any, p: Prospect, trial_days: int, demo_link: str = "", offer: str = "agent") -> str | None:
    writer = getattr(llm, "write", None)
    if writer is None:
        return None
    template = SITE_OFFER_WRITER if offer == "site" else SALES_WRITER
    instruction = template.format(
        language="Kyrgyz" if p.language == "ky" else "Russian", niche=get_pack(p.niche).label, trial_days=trial_days
    )
    facts = "\n".join(f"{k}: {v}" for k, v in (
        ("Business", p.name), ("Type", get_pack(p.niche).label), ("City", p.city), ("Contact person", p.contact_name),
        ("Instagram", p.instagram), ("Notes", p.notes), ("Demo link", demo_link),
    ) if v)
    return writer(instruction, facts, empty_usage())


PILOT_DEFAULT_DAYS = 14
PILOT_TZ = "Asia/Bishkek"


def _pilot_period(request: Request) -> tuple[str, str, Any, Any]:
    """Local dates from the query (YYYY-MM-DD, both inclusive) and the UTC bounds [since, until)."""
    from datetime import date, datetime as dt

    from ..timeutil import local_now, local_to_utc

    today = local_now(PILOT_TZ).date()

    def parse(name: str, default: date) -> date:
        try:
            return date.fromisoformat(request.query_params.get(name, "")[:10])
        except ValueError:
            return default

    end = parse("until", today)
    start = parse("since", end - timedelta(days=PILOT_DEFAULT_DAYS - 1))
    if start > end:
        start, end = end, start
    since = local_to_utc(dt.combine(start, dt.min.time()), PILOT_TZ)
    until = local_to_utc(dt.combine(end + timedelta(days=1), dt.min.time()), PILOT_TZ)
    return start.isoformat(), end.isoformat(), since, until


@router.get("/owner/pilot")
def owner_pilot(request: Request):
    from .. import pilot

    _owner(request)
    start, end, since, until = _pilot_period(request)
    from .. import founder_digest, retention

    now = utcnow()
    with new_session() as s:
        rows, total = pilot.report(s, since, until, now)
        kept_rows, kept = retention.report(s, now)
        weekly = founder_digest.recent(s)
    return _owner_render(request, "owner_pilot.html", rows=rows, total=total, since=start, until=end,
                         kept_rows=kept_rows, kept=kept, now=now, weekly=weekly)


@router.get("/owner/pilot.csv")
def owner_pilot_csv(request: Request):
    from .. import pilot

    _owner(request)
    start, end, since, until = _pilot_period(request)
    with new_session() as s:
        rows, total = pilot.report(s, since, until, utcnow())
    return Response(pilot.to_csv(rows, total), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="joop-pilot-{start}-{end}.csv"'})


@router.get("/owner/kyrgyz")
def kyrgyz_page(request: Request):
    """Every fixed Kyrgyz phrase in the product, for a native speaker (joop/ky_phrases.py)."""
    _owner(request)
    from ..ky_phrases import collect

    return _owner_render(request, "owner_kyrgyz.html", phrases=collect())


@router.get("/owner/kyrgyz.csv")
def kyrgyz_csv(request: Request):
    _owner(request)
    from ..ky_phrases import collect, to_csv

    return Response(to_csv(collect()), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="joop-kyrgyz-phrases.csv"'})


@router.get("/owner/playbook")
def playbook_page(request: Request):
    """The founder's sales playbook: the first-ten moves, prices, objections, where to look, week one."""
    _owner(request)
    s = _settings(request)
    price = f"{s.price_som:,}".replace(",", " ") if s.price_som else "— (PRICE_SOM не задан)"
    return _owner_render(request, "owner_playbook.html", base=s.public_base_url or "https://…", price=price, trial_days=s.trial_days)


@router.get("/owner/prospects")
def prospects_page(request: Request, status: str = ""):
    _owner(request)
    with new_session() as s:
        q = select(Prospect).order_by(Prospect.updated_at.desc())
        if status in PROSPECT_STATUSES:
            q = q.where(Prospect.status == status)
        items = s.exec(q).all()
        counts = dict(s.exec(select(Prospect.status, func.count()).group_by(Prospect.status)).all())
    return _owner_render(request, "owner_prospects.html", items=items, counts=counts, statuses=PROSPECT_STATUSES,
                         packs=picker_packs(), current=status, base=_settings(request).public_base_url)


def _prospect_from(row: dict[str, str]) -> Prospect | None:
    name = (row.get("name") or row.get("название") or "").strip()
    if not name:
        return None
    niche = (row.get("niche") or row.get("ниша") or "other").strip()
    return Prospect(
        name=name[:120], niche=niche if niche in all_packs() else "other",
        city=(row.get("city") or row.get("город") or "Бишкек").strip()[:60],
        contact_name=(row.get("contact") or row.get("контакт") or "").strip()[:80],
        phone=(row.get("phone") or row.get("телефон") or "").strip()[:40],
        instagram=(row.get("instagram") or "").strip().lstrip("@")[:60],
        notes=(row.get("notes") or row.get("заметки") or "").strip()[:500],
        language="ky" if (row.get("language") or row.get("язык") or "").strip().lower() in {"ky", "кыргызча", "кырг"} else "ru",
    )


@router.post("/owner/prospects")
def prospects_add(
    request: Request, name: str = Form(""), niche: str = Form("other"), phone: str = Form(""), instagram: str = Form(""),
    contact: str = Form(""), notes: str = Form(""), language: str = Form("ru"), csv_text: str = Form(""), csrf: str = Form(""),
):
    _owner(request)
    _check_csrf(request, csrf)
    added = 0
    with new_session() as s:
        if csv_text.strip():
            reader = csv.DictReader(io.StringIO(csv_text.strip()))
            for row in reader:
                p = _prospect_from({(k or "").strip().lower(): (v or "") for k, v in row.items()})
                if p:
                    s.add(p)
                    added += 1
        else:
            p = _prospect_from({"name": name, "niche": niche, "phone": phone, "instagram": instagram, "contact": contact,
                                "notes": notes, "language": language})
            if p:
                s.add(p)
                added = 1
        s.commit()
    _flash(request, f"Добавлено: {added}." if added else "Нечего добавлять: нужно хотя бы название.", "ok" if added else "error")
    return _back("/owner/prospects")


@router.post("/owner/prospects/{pid}")
def prospect_action(request: Request, pid: int, action: str = Form(""), status: str = Form(""), message: str = Form(""),
                    source: str = Form(""), csrf: str = Form("")):
    _owner(request)
    _check_csrf(request, csrf)
    settings = _settings(request)
    now = utcnow()
    with new_session() as s:
        p = s.get(Prospect, pid)
        if p is None:
            raise HTTPException(status_code=404)
        if action == "status" and status in PROSPECT_STATUSES:
            p.status = status
        elif action == "save":
            p.message = message.strip()[:2000]
        elif action == "demo":
            if p.demo_business_id is None:
                password = secrets.token_urlsafe(9)
                b = create_business(s, slug=unique_slug(s, p.name), name=p.name, password=password, niche=p.niche, demo=True, now_utc=now)
                billing.start_trial(s, b, settings.trial_days, now, "prospect", p.contact_name, p.phone)
                p.demo_business_id = b.id
                p.status = "demo" if p.status in {"new", "contacted", "replied"} else p.status
                _flash(request, f"Демо создано. Логин: {b.slug}, пароль: {password} (покажется один раз).")
            else:
                _flash(request, "Демо уже есть.", "error")
        elif action == "pitch":  # a demo on the prospect's own price list (joop/pitch.py)
            text = source.strip()[:6000]
            if not text:
                _flash(request, "Вставьте прайс из поста или сайта компании.", "error")
                return _back(f"/owner/prospects#p{pid}")
            rt = _rt(request)
            s.info["atomic"] = True  # a demo that fails halfway is rolled back whole, model calls included
            try:
                b, problem = pitch.build(s, rt.get_llm(), p, text, settings.trial_days, now)
                if b is not None:
                    pitch.run_dialogue(s, b, rt.get_llm, p.language, now, settings.public_base_url)
            except Exception:
                log.exception("Pitch demo failed")
                b, problem = None, f"ИИ сейчас недоступен. {health.check_hint(sentence=True)}."
            if b is None:
                s.rollback()
                _flash(request, problem, "error")
                return _back(f"/owner/prospects#p{pid}")
            p.status = "demo" if p.status in {"new", "contacted", "replied"} else p.status
            p.updated_at = now
            s.add(p)
            s.commit()
            return _back(f"/owner/prospects/{pid}/pitch")
        elif action in {"draft", "draft_site"}:
            demo_link = ""
            if p.demo_business_id and settings.public_base_url:
                demo_link = f"{settings.public_base_url}/login"
            try:
                text = draft_message(_rt(request).get_llm(), p, settings.trial_days, demo_link,
                                     offer="site" if action == "draft_site" else "agent")
            except Exception:
                log.exception("Sales draft failed")
                text = None
            if text:
                p.message = text.strip()
                _flash(request, "Черновик готов. Проверьте, поправьте и отправьте сами.")
            else:
                _flash(request, f"ИИ не смог написать черновик. {health.check_hint(sentence=True)}.", "error")
        elif action == "delete":
            s.delete(p)
            s.commit()
            return _back("/owner/prospects")
        else:
            raise HTTPException(status_code=400)
        p.updated_at = now
        s.add(p)
        s.commit()
    return _back(f"/owner/prospects#p{pid}")


# --- stories for Joop's own Instagram --------------------------------------------------------------------


def _story_context(request: Request) -> dict:
    import random

    settings = _settings(request)
    host = (settings.public_base_url or "").removeprefix("https://").removeprefix("http://")
    rnd = random.Random(7)  # the same sprinkle of stars on every render
    return {"handle": f"@{settings.instagram_handle}" if settings.instagram_handle else (host or "Joop AI"),
            "site": host or "joop.kg", "dots": [(rnd.randint(40, 1040), rnd.randint(200, 1800)) for _ in range(70)], "mark": stories.mark}


@router.get("/owner/stories")
def stories_page(request: Request):
    """Every story slide, scaled down, with a link to the full 1080 × 1920 page the founder screenshots or exports."""
    _owner(request)
    with new_session() as s:
        real = s.exec(select(Business).where(Business.slug.not_like("site-demo-%")).order_by(Business.id)).all()
    return _owner_render(request, "owner_stories.html", sets=stories.SETS, slides=stories.all_slides(), businesses=real,
                         handle=_story_context(request)["handle"])


@router.get("/owner/stories/case/{bid}")
def story_case(request: Request, bid: int, days: int = 30):
    """The case slide, from the database: appears only for a real business with real numbers."""
    from .. import case

    _owner(request)
    with new_session() as s:
        b = s.get(Business, bid)
        if b is None:
            raise HTTPException(status_code=404)
        c = case.build(s, b, utcnow(), days=days)
    stats = [(str(c.conversations), "клиентов ответил ИИ"), (f"{c.off_pct}%", "из них в нерабочее время"), (str(c.bookings), "записей сделал")]
    if c.value_som:
        stats.append((case.som(c.value_som) + " сом", "по прайсу компании"))
    slide = {"kind": "case", "set_title": "Кейсы", "n": 0, "head": b.name, "initial": (b.name.strip("«» ")[:1] or "J").upper(),
             "sub": f"{c.niche} · {c.days} дней с Joop AI", "stats": stats,
             "note": "Цифры из базы Joop за период, тестовые чаты не входят" if c.conversations else "Клиенты ещё не писали — кейса пока нет"}
    return templates.TemplateResponse(request, "story.html", {"request": request, "s": slide, **_story_context(request)})


@router.get("/owner/stories/{name}")
def story_slide(request: Request, name: str):
    _owner(request)
    slide = next((x for x in stories.all_slides() if x["name"] == name), None)
    if slide is None:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(request, "story.html", {"request": request, "s": slide, **_story_context(request)})


@router.get("/owner/business/{bid}/memo")
def business_memo(request: Request, bid: int):
    """A printable A4 sheet for the owner on the day they say «да»: how to log in, the first 15 minutes, week one."""
    _owner(request)
    st = _settings(request)
    with new_session() as s:
        b = s.get(Business, bid)
        if b is None:
            raise HTTPException(status_code=404)
        bot = f"t.me/{b.telegram_bot_username}" if b.telegram_bot_token and b.telegram_bot_username else ""
        contact = " · ".join(x for x in (f"Telegram @{st.contact_telegram}" if st.contact_telegram else "", st.contact_phone,
                                         st.contact_email) if x)
        return templates.TemplateResponse(request, "owner_memo.html", {
            "request": request, "b": b, "bot": bot, "contact": contact, "base": _base_url(request).rstrip("/"),
            "today": utc_to_local(utcnow(), b.timezone).strftime("%d.%m.%Y")})


@router.get("/owner/business/{bid}/case")
def business_case(request: Request, bid: int, days: int = 30, lang: str = "ru"):
    """A case with real numbers for one business: a page to screenshot for Instagram or send as a link."""
    from .. import case

    _owner(request)
    with new_session() as s:
        b = s.get(Business, bid)
        if b is None:
            raise HTTPException(status_code=404)
        c = case.build(s, b, utcnow(), days=days, lang=lang)
        period = f"{utc_to_local(c.since, b.timezone):%d.%m.%Y} — {utc_to_local(c.until, b.timezone):%d.%m.%Y}"
        return templates.TemplateResponse(request, "owner_case.html", {"request": request, "c": c, "b": b, "period": period})


@router.get("/owner/prospects/{pid}/pitch")
def prospect_pitch(request: Request, pid: int):
    """Phone-sized page of the demo dialogue, for the screenshot in the first message."""
    _owner(request)
    with new_session() as s:
        p = s.get(Prospect, pid)
        if p is None or not p.demo_business_id:
            raise HTTPException(status_code=404)
        b = s.get(Business, p.demo_business_id)
        conv = s.exec(select(Conversation).where(Conversation.business_id == b.id, Conversation.channel == "console",
                                                 Conversation.chat_id == pitch.PITCH_CHAT)).first()
        messages = list(s.exec(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id)).all()) if conv else []
        services = s.exec(select(Service).where(Service.business_id == b.id).order_by(Service.sort)).all()
        return templates.TemplateResponse(request, "owner_pitch.html", {
            "request": request, "p": p, "b": b, "messages": messages, "services": services, "outreach": pitch.outreach(p),
            "csrf": _csrf(request), "tz": b.timezone, "check_hint": health.check_hint(sentence=True),
        })


# --- partners (referral program) ------------------------------------------------------------------


@router.get("/r/{code}")
def referral_link(request: Request, code: str):
    """Short link a partner shares: remembers the partner and opens the landing page."""
    with new_session() as s:
        if partners.find_active(s, code):
            request.session["ref"] = code.strip().lower()
    return RedirectResponse("/", status_code=303)


@router.get("/partner/{secret}")
def partner_page(request: Request, secret: str):
    """The partner's own page: their link, businesses they brought, money earned. The URL is the password."""
    if len(secret) < 16:
        raise HTTPException(status_code=404)
    with new_session() as s:
        partner = s.exec(select(Partner).where(Partner.secret == secret)).first()
        if partner is None:
            raise HTTPException(status_code=404)
        st = partners.stats(s, partner, utcnow())
    base = _settings(request).public_base_url
    return _owner_render(request, "partner.html", st=st, link=f"{base}/r/{partner.code}" if base else f"/r/{partner.code}",
                         price=_settings(request).price_som)


@router.get("/owner/partners")
def owner_partners(request: Request):
    _owner(request)
    now = utcnow()
    with new_session() as s:
        items = [partners.stats(s, p, now) for p in s.exec(select(Partner).order_by(Partner.id.desc())).all()]
    return _owner_render(request, "owner_partners.html", items=items, base=_settings(request).public_base_url)


@router.post("/owner/partners")
def owner_partner_add(request: Request, name: str = Form(""), phone: str = Form(""), percent: int = Form(20),
                      code: str = Form(""), csrf: str = Form("")):
    _owner(request)
    _check_csrf(request, csrf)
    if len(name.strip()) < 2:
        _flash(request, "Укажите имя партнёра.", "error")
        return _back("/owner/partners")
    with new_session() as s:
        p = partners.new_partner(s, name, phone, percent, code)
        s.commit()
        _flash(request, f"Партнёр добавлен. Ссылка: /r/{p.code}. Личная страница партнёра: /partner/{p.secret} — отправьте её ему.")
    return _back("/owner/partners")


@router.post("/owner/partners/{pid}")
def owner_partner_action(request: Request, pid: int, action: str = Form(""), amount: int = Form(0), note: str = Form(""),
                         csrf: str = Form("")):
    _owner(request)
    _check_csrf(request, csrf)
    with new_session() as s:
        p = s.get(Partner, pid)
        if p is None:
            raise HTTPException(status_code=404)
        if action == "payout" and amount > 0:
            s.add(PartnerPayout(partner_id=pid, amount_som=amount, note=note.strip()[:200]))
            _flash(request, f"Выплата {amount} сом партнёру {p.name} записана.")
        elif action == "toggle":
            p.active = not p.active
            s.add(p)
            _flash(request, f"{p.name}: {'активен' if p.active else 'отключён'}.")
        else:
            raise HTTPException(status_code=400)
        s.commit()
    return _back("/owner/partners")
