"""FastAPI application: the business admin panel and the channel webhooks."""

from __future__ import annotations

import json
import logging
import secrets
import time as time_module
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import anyio
from fastapi import APIRouter, BackgroundTasks, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import func
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from ..channels.base import IncomingMessage
from ..channels.meta import parse_meta_payload, verify_signature
from ..channels.telegram import bot_id, parse_update
from ..config import Settings, get_settings
from ..db import init_db, new_session
from ..dispatch import admin_chat_ids, admin_link, alert_chats, alerts_other_bot, notify_admins, process_chat, process_incoming
from .. import missed_calls, tgbusiness, workers
from ..catalog import parse_price
from ..models import (TAKEOVER_CHOICES, Booking, Business, Conversation, ConversationNote, Faq, Lead, Message, Order, OrderLine, PanelUser, Service,
                      SignatureClick, Slot, Staff, Stay, StockMove, WaitlistEntry, takeover_words)
from ..niches import all_packs, get_pack, joined, picker_packs
from ..agent.engine import default_greeting
from ..lang import plural
from ..phone import display_phone, normalize_phone
from .. import health as model_health  # `health` here is the /health route
from .. import billing, cash, confirm, customers, deposits, free_plan, funnel, gaps, holidays, ig_comments, ig_login, order_status, period_end, quick_replies, samples, schedule, staff_reply, stock, waitlist, weekly_review
from ..faq_gaps import open_gaps
from ..reschedule import (Cancelled, blocked as move_blocked, cancel as cancel_core, cancel_blocked, reschedule, staff_cancel_message,
                          tell_cancelled)
from ..runtime import Runtime
from ..scheduler import Scheduler
from ..security import hash_password, new_link_code, new_secret, new_test_code, same_secret, verify_password
from ..slots import CLOSED, add_slots, close_dates, drop_slots, free_on_day, generate_slots, parse_times, release_slot, resize_group, seats_left, seats_needed
from ..stats import TEST_CHANNEL, activity, by_hour, hour_bars, made_in_test
from ..timeutil import (WEEKDAYS_SHORT, fmt_date_long, fmt_dt, fmt_slot, local_now, parse_days_off, parse_hhmm, read_closed_dates,
                        show_closed_dates, utc_to_local, utcnow)

log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.filters["local"] = lambda dt, tz: fmt_dt(utc_to_local(dt, tz)) if dt else ""
templates.env.globals["customers_counted"] = customers.counted  # «Заказов» for a shop, «Визитов» for a salon
templates.env.filters["local_day"] = lambda dt, tz, fmt="%d.%m.%Y": utc_to_local(dt, tz).strftime(fmt) if dt else ""
templates.env.filters["slot"] = lambda dt: fmt_slot(dt) if dt else ""
templates.env.filters["dt"] = fmt_dt
templates.env.globals["takeover_words"] = takeover_words
templates.env.globals["takeover_choices"] = TAKEOVER_CHOICES

def nav_for(business: Business | None) -> list[tuple[str, str, str]]:
    """Panel sections for this business's niche: a cafe gets orders, a wholesaler has no slots."""
    pack = get_pack(business.niche if business else None)
    # Visits exist only where customers book a time: a business that only takes requests (an event agency, a repair
    # shop, tours) gets them as «Заявки» to call back, so it has no «Записи» that would stay empty and no ratings after
    # visits. Its people (hosts, masters, guides) are still the ones the AI offers.
    books = pack.has("booking")
    people = books or pack.has("request") or pack.has("stay")
    items = [("/panel", "dashboard", "Сводка"), ("/panel/conversations", "conversations", "Диалоги"), ("/panel/customers", "customers", "Клиенты")]
    if pack.has("order"):
        items.append(("/panel/orders", "orders", "Заказы"))
    if books:
        items.append(("/panel/bookings", "bookings", "Записи"))
    if pack.has("booking"):
        items.append(("/panel/slots", "slots", "Окна"))
    if pack.has("stay"):
        items.append(("/panel/stays", "stays", f"Брони {pack.stay_noun}"))
    items.append(("/panel/leads", "leads", "Заявки"))
    if pack.offers("deals"):  # sales that take weeks and a manager: a flat, a wholesale batch, a banquet
        items.append(("/panel/deals", "deals", "Сделки"))
    items.append(("/panel/funnel", "funnel", "Воронка"))
    if pack.has("booking"):
        items.append(("/panel/cash", "cash", "Касса"))
    if pack.offers("level_test"):
        items.append(("/panel/tests", "tests", "Тест на уровень"))
    items.append(("/panel/services", "services", pack.catalog_label))
    items.append(("/panel/stock", "stock", "Склад"))
    items.append(("/panel/menu", "menu", pack.online_label))
    if books:
        items.append(("/panel/followups", "followups", "Отзывы и возврат"))
    elif pack.offers("repeat_order"):  # no visits to rate; the reminder to repeat an order is switched on there
        items.append(("/panel/followups", "followups", REPEAT_ORDERS))
    if pack.has("booking"):
        items.append(("/panel/gaps", "gaps", "Пустые окна"))
    items.append(("/panel/replies", "replies", "Готовые ответы"))
    items.append(("/panel/card", "card", "Табличка на стойку"))
    items.append(("/panel/broadcasts", "broadcasts", "Рассылки"))
    if pack.offers("memberships"):
        items.append(("/panel/memberships", "memberships", "Абонементы"))
    if pack.offers("jobs"):
        items.append(("/panel/jobs", "jobs", "Заказы в работе"))
    if people:
        items.append(("/panel/staff", "staff", pack.resource_label))
    items += [("/panel/faq", "faq", "Вопросы"), ("/panel/settings", "settings", "Настройки"), ("/panel/channels", "channels", "Каналы"),
              ("/panel/accounts", "accounts", "Доступ сотрудников"), ("/panel/api", "api", "API и вебхуки")]
    items[1:1] = [("/panel/setup", "setup", "Запуск"), ("/panel/try", "try", "Проверить ИИ")]
    items.append(("/panel/billing", "billing", "Оплата"))
    return items
NAV_GROUPS = (
    ("Работа", {"dashboard", "conversations", "customers", "orders", "bookings", "stays", "leads", "deals", "funnel", "cash", "jobs"}),
    ("Инструменты", {"slots", "tests", "menu", "followups", "gaps", "broadcasts", "memberships", "card", "stock", "replies"}),
    ("Настройка", {"setup", "try", "services", "staff", "faq", "settings", "channels", "accounts", "api", "billing"}),
)


MORE = "Ещё"
REPEAT_ORDERS = "Повторные заказы"  # /panel/followups for a business that takes orders and books no visits
# Sections every business has but few open in the first weeks. They stay one tap away, folded under «Ещё», so a
# new owner reads a menu of what the business does every day. Nothing is switched off: each opens by its link.
NAV_MORE = {"funnel", "cash", "followups", "gaps", "replies", "card", "broadcasts", "accounts", "api"}


def nav_more(business: Business | None) -> set[str]:
    """What is folded under «Ещё» for this niche: the common extras, and the stock for a business that takes no
    orders for goods (a salon counts no bottles; a shop does). «Повторные заказы» of a business that delivers the
    same list again and again (water, groceries) stays in sight: it is how its customers come back."""
    pack = get_pack(business.niche if business else None)
    books = pack.has("booking") or pack.has("request")
    more = NAV_MORE | (set() if pack.has("order") else {"stock"})
    return more - {"followups"} if pack.offers("repeat_order") and not books else more


def nav_groups(items: list[tuple[str, str, str]], more: set[str] = frozenset()) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """The same sections, grouped for the sidebar; order inside a group follows nav_for. Sections in `more` go to
    the last group, «Ещё», which the page shows folded."""
    main = [i for i in items if i[1] not in more]
    groups = [(title, [i for i in main if i[1] in keys]) for title, keys in NAV_GROUPS]
    known = set().union(*(keys for _, keys in NAV_GROUPS))
    rest = [i for i in main if i[1] not in known]
    if rest:
        groups[-1][1].extend(rest)
    groups.append((MORE, [i for i in items if i[1] in more]))
    return [(t, g) for t, g in groups if g]


TIMEZONES = ["Asia/Bishkek", "Asia/Almaty", "Asia/Tashkent", "Asia/Dushanbe", "Europe/Moscow"]
CHANNEL_NAMES = {"telegram": "Telegram", "whatsapp": "WhatsApp", "instagram": "Instagram", "web": "Чат на сайте", "console": "Тест"}


def booking_origin(b: Booking) -> str:
    """Where a booking came from: a partner's system or another assistant (joop/api.py, joop/mcp.py), the chat channel,
    or a person in the panel or the app (no channel)."""
    if b.source == "api":
        return "через API"
    if b.source == "page":  # the customer picked the time on /m/<slug>/book (joop/page_booking.py)
        return "со страницы записи"
    if not b.channel:
        return "вручную"
    name = CHANNEL_NAMES.get(b.channel, b.channel)
    return name if b.source == "ai" else f"{name}, записал человек"


templates.env.filters["origin"] = booking_origin
templates.env.filters["forms"] = plural  # {{ n|forms('диалог', 'диалога', 'диалогов') }}
templates.env.filters["phone"] = display_phone  # +996 777 444 555
templates.env.filters["joined"] = joined  # {{ pack.results('gen')|joined }}: «заказов и броней»


def _media_link(text: str) -> str:
    from .media import link_label

    return link_label(text)


templates.env.filters["media_link"] = _media_link  # «Открыть фото» under a customer's attachment (joop/web/media.py)


def spheres(n: int) -> str:
    """«35 сфер», «41 сфера», «42 сферы»."""
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} сфера"
    return f"{n} сферы" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else f"{n} сфер"


def sphere_count() -> int:
    """Kinds of business the site offers: the niche picker without «Другой бизнес», as the home page counts them."""
    return sum(1 for key in picker_packs() if key != "other")


templates.env.filters["spheres"] = spheres
templates.env.globals["sphere_count"] = sphere_count

router = APIRouter()


class LoginRequired(Exception):
    pass


# --- helpers -----------------------------------------------------------------------------------


def _rt(request: Request) -> Runtime:
    return request.app.state.rt


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _csrf(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(24)
        request.session["csrf"] = token
    return token


def _check_csrf(request: Request, token: str) -> None:
    expected = request.session.get("csrf", "")
    if not token or not expected or not same_secret(token, expected):
        raise HTTPException(status_code=403, detail="Форма устарела. Обновите страницу и повторите.")


def _flash(request: Request, text: str, kind: str = "ok") -> None:
    items = list(request.session.get("flash", []))
    items.append([kind, text])
    request.session["flash"] = items


def _bid(request: Request) -> int:
    bid = request.session.get("bid")
    if not isinstance(bid, int):
        raise LoginRequired
    return bid


# Panel sections only the owner (the company password) opens; staff logins (PanelUser) do the daily work.
OWNER_ONLY = ("/panel/settings", "/panel/channels", "/panel/altegio", "/panel/crm", "/panel/business-os", "/panel/api",
              "/panel/setup", "/panel/billing",
              "/panel/accounts", "/panel/broadcasts", "/panel/example", "/panel/deals/settings")
# The site chat (webchat.py) runs in an iframe on the business's own site; every other page refuses to be framed.
EMBEDDABLE = ("/c/",)
OWNER_NAV = {"settings", "channels", "setup", "billing", "accounts", "broadcasts", "api"}
# A master's own login (PanelUser.staff_id) opens only her bookings, customers and cash; everything else is the
# whole business's data. "/panel" sends her to her bookings.
MASTER_PATHS = ("/panel/bookings", "/panel/customers", "/panel/cash")
MASTER_NAV = {"bookings", "customers", "cash"}


def _business(s: Session, request: Request) -> Business:
    business = s.get(Business, _bid(request))
    if business is None:
        request.session.clear()
        raise LoginRequired
    if request.session.get("opw") != owner_mark(business):  # the company password changed since this login
        request.session.clear()
        raise LoginRequired
    uid = request.session.get("uid")
    if uid is not None:  # a staff login: still active, and only the daily-work sections
        user = s.get(PanelUser, uid)
        if user is None or not user.active or user.business_id != business.id \
                or request.session.get("pw") != user.password_hash[-16:]:  # a new password ends old sessions
            request.session.clear()
            raise LoginRequired
        if request.url.path.startswith(OWNER_ONLY):
            raise HTTPException(status_code=403, detail="Этот раздел открывает только владелец: войдите паролем компании.")
        path = request.url.path
        if user.staff_id and get_pack(business.niche).ties_logins and path != "/panel" and not path.startswith(MASTER_PATHS):
            raise HTTPException(status_code=403, detail="Этот раздел мастеру не открыт: здесь данные всей компании.")
    return business


def _is_owner(request: Request) -> bool:
    return request.session.get("uid") is None


def _staff_scope(s: Session, request: Request) -> int | None:
    """The master's own Staff id when this login is a master's; None for the owner and ordinary staff logins."""
    uid = request.session.get("uid")
    if uid is None:
        return None
    user = s.get(PanelUser, uid)
    if not user or not user.staff_id:
        return None
    business = s.get(Business, user.business_id)
    return user.staff_id if business and get_pack(business.niche).ties_logins else None


def _own_booking(s: Session, request: Request, item_id: int, business_id: int) -> Booking:
    """A booking of this business — and, for a master's login, one of hers."""
    row = _own(s, Booking, item_id, business_id)
    mine = _staff_scope(s, request)
    if mine and row.staff_id != mine:
        raise HTTPException(status_code=404)
    return row


def _who(request: Request) -> str:
    """The name shown next to what this person did: a staff login's name, or "Владелец"."""
    return str(request.session.get("who") or "Владелец")


def _own(s: Session, model: Any, obj_id: int, business_id: int) -> Any:
    obj = s.get(model, obj_id)
    if obj is None or obj.business_id != business_id:
        raise HTTPException(status_code=404)
    return obj


def _nav(request: Request, business: Business | None) -> list[tuple[str, str, str]]:
    items = nav_for(business)
    if _is_owner(request):
        return items
    if request.session.get("master"):
        return [i for i in items if i[1] in MASTER_NAV]
    return [i for i in items if i[1] not in OWNER_NAV]


SUPPORT_DAYS = 30


def _support(request: Request, business: Business | None) -> dict | None:
    """The founder's own contacts, shown in the panel during a business's first month: a named person who
    answers within an hour beats a help page (the strategy's "support is the product")."""
    s = _settings(request)
    if business is None or not (s.contact_phone or s.contact_telegram):
        return None
    if business.created_at and (utcnow() - business.created_at).days > SUPPORT_DAYS:
        return None
    return {"phone": s.contact_phone, "telegram": s.contact_telegram,
            "wa": "".join(ch for ch in s.contact_phone if ch.isdigit())}


def _render(request: Request, template: str, active: str, business: Business | None = None, **ctx: Any):
    ctx.update(
        request=request,
        business=business,
        csrf=_csrf(request),
        flashes=request.session.pop("flash", []),
        nav=_nav(request, business),
        nav_groups=nav_groups(_nav(request, business), nav_more(business)),
        nav_more=MORE,
        who=_who(request) if request.session.get("bid") else "",
        owner=_is_owner(request),
        support=_support(request, business),
        pack=get_pack(business.niche if business else None),
        active=active,
        alerts_on=bool(business and alert_chats(business)),  # «…и придёт вам в Telegram» only when it will
        period=_period_banner(business),
    )
    return templates.TemplateResponse(request, template, ctx)


def _period_banner(business: Business | None):
    """The AI is about to stop, or has, for the subscription: a line on top of every page (joop/period_end.py)."""
    if business is None or business.id is None:
        return None
    with new_session() as s:
        return period_end.banner(s, business, utcnow())


def _base_url(request: Request) -> str:
    """Public address for links sent to customers: PUBLIC_BASE_URL, else the address this request came to."""
    return _settings(request).public_base_url or str(request.base_url).rstrip("/")


def _back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def _now_local(business: Business) -> datetime:
    return utc_to_local(utcnow(), business.timezone)


# --- auth ----------------------------------------------------------------------------------------


@router.get("/health")
def health(request: Request):
    """For the uptime check (deploy/uptime.py): it alerts on anything but 200 with ok."""
    from .. import ops

    problem = ops.db_write_problem(_settings(request).database_url)
    if problem:
        return JSONResponse({"ok": False, "error": problem}, status_code=503)
    return {"ok": True}


def _site(request: Request, template: str, **ctx: Any):
    s = _settings(request)
    ctx.update(
        request=request,
        legal_name=s.company_legal_name,
        email=s.contact_email,
        phone=s.contact_phone,
        telegram=s.contact_telegram,
        updated=ctx.pop("updated", "29.10.2026"),
    )
    return templates.TemplateResponse(request, template, ctx)


_daily: dict[str, tuple[str, int]] = {}  # small in-memory counters keyed by day: signature clicks per address, comment openings
SIGNATURE_PER_ADDRESS = 20  # clicks a day counted from one address: a loop must not inflate the master's number
PREVIEW_AGENTS = ("TelegramBot", "WhatsApp", "facebookexternalhit", "Twitterbot", "Slackbot", "LinkedInBot")


def daily_count(key: str, day: str) -> int:
    d, n = _daily.get(key, (day, 0))
    return n if d == day else 0


def daily_bump(key: str, day: str) -> None:
    if len(_daily) > 20000:
        _daily.clear()
    _daily[key] = (day, daily_count(key, day) + 1)


@router.get("/sw.js")
def service_worker():
    """The service worker must live at the root so its scope covers /panel; the file itself sits in static/pwa."""
    return FileResponse(BASE_DIR / "static" / "pwa" / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@router.get("/offline")
def offline_page(request: Request):
    return templates.TemplateResponse(request, "offline.html", {"request": request})


@router.get("/ai/{slug}")
def from_signature(request: Request, slug: str):
    """The link in a free business's AI signature: count the visit (once per browser a day, not for link-preview
    crawlers, at most a few per address), remember where it came from, show the site."""
    day = local_now(None).strftime("%Y-%m-%d")
    agent = request.headers.get("user-agent", "")
    crawler = any(x.lower() in agent.lower() for x in PREVIEW_AGENTS)
    seen = request.session.get("from_ai") == slug and request.session.get("from_ai_day") == day
    with new_session() as s:
        b = s.exec(select(Business).where(Business.slug == slug)).first()
        if b is not None and not crawler:
            ip = client_ip(request)
            if not seen and daily_count(f"ai:{ip}", day) < SIGNATURE_PER_ADDRESS:
                daily_bump(f"ai:{ip}", day)
                s.add(SignatureClick(business_id=b.id))
                s.commit()
            request.session["from_ai"], request.session["from_ai_day"] = slug, day
    return RedirectResponse("/", status_code=303)


@router.get("/")
def landing(request: Request):
    s = _settings(request)
    packs = {k: p for k, p in picker_packs().items() if k != "other"}
    return _site(request, "site_home.html", packs=packs, price=s.price_som, trial_days=s.trial_days, signup=s.signup_enabled,
                 live_demo=s.site_demo_daily_limit > 0 and bool(s.model_key) and not model_health.failing(utcnow()),
                 csrf=_csrf(request))


# What the features page lists: each item is something the code does today (module in brackets for the next reader).
FEATURE_GROUPS = [
    {"title": "ИИ-администратор", "cards": [
        ("Отвечает в четырёх каналах", "WhatsApp, Instagram Direct, Telegram и чат на сайте — в одном месте, днём и ночью."),  # channels/
        ("Записывает в свободное время", "Окна берутся из вашего графика и графика мастеров; занятое время ИИ не предложит."),  # slots
        ("Принимает заказы", "Из вашего меню, с адресом и временем доставки; остаток на складе проверяет код."),  # engine, stock
        ("Понимает голосовые", "Голосовое сообщение клиента распознаётся, и ИИ отвечает на него как на текст."),  # voice
        ("По-кыргызски и по-русски", "Отвечает на языке клиента и знает кыргызские названия ваших услуг."),  # kyrgyz, lang
        ("Отвечает на комментарии", "На вопрос под постом в Instagram — ответ в Direct, чтобы клиент не ушёл."),  # ig_comments
        ("Предоплата и допуслуга", "Просит предоплату после записи и предлагает одну допуслугу к ней — если вы включили."),  # deposits, upsell
        ("Не теряет клиентов при сбое", "Если ИИ недоступен, вопрос уходит команде, а клиенту ответят, когда ИИ снова заработает."),  # recovery
    ]},
    {"title": "Записи и клиенты", "cards": [
        ("Напоминания и подтверждения", "Накануне визита — напоминание; клиент отвечает «да», и визит подтверждён."),  # confirm
        ("Лист ожидания", "Освободилось время — первым узнаёт тот, кто его ждал."),  # waitlist
        ("Отзывы и возврат", "После визита — просьба оценить, позже — приглашение прийти снова."),  # followups
        ("Карточки клиентов", "Визиты, траты, заметки и теги собираются сами; выгрузка в Excel."),  # customers
        ("Воронка", "Заявки по этапам: новая, в работе, записан, пришёл, потерян."),  # funnel
        ("Абонементы", "Учёт пакетов визитов; ИИ отвечает клиенту, сколько осталось."),  # memberships
        ("Постоянные клиенты", "ИИ знает прошлые визиты клиента и его ближайшую запись."),  # regulars
        ("Онлайн-запись по ссылке", "Клиент сам выбирает мастера и свободное время — без переписки; запись сразу в графике."),  # menu, booking_page
    ]},
    {"title": "Деньги и товары", "cards": [
        ("Касса", "Оплаты визитов наличными, картой и переводом; день, месяц, по мастерам; отметка о чеке ККМ."),  # cash
        ("Склад и инвентаризация", "Остатки товаров, списание по заказам, возврат при отмене, пересчёт."),  # stock
        ("Пустые окна", "Свободное время на неделю вперёд и готовые приглашения постоянным клиентам, которым пора прийти."),  # gaps
        ("Рассылки", "Сообщение клиентам по группам: все, давно не были, по услуге; отписка словом «стоп»."),  # broadcasts
    ]},
    {"title": "Команда и интеграции", "cards": [
        ("Роли и доступы", "Владелец, администраторы и мастера: мастер видит только свои записи, клиентов и кассу."),  # accounts
        ("Готовые ответы и заметки", "Частые ответы в одно нажатие, заметки для своих, чёрный список для спама."),  # quick_replies
        ("Сводка владельцу", "Утром — итоги вчерашнего дня в Telegram; цифры по команде в чате команды."),  # scheduler, owner_commands
        ("Приложение на телефон", "Панель ставится на главный экран телефона как приложение."),  # pwa
        ("API и вебхуки", "Записи, заказы и клиенты уходят в 1С, Google Таблицы, Make или вашу программу."),  # api
        ("amoCRM и Altegio", "Заявки уходят в amoCRM; для салона на Altegio прайс, мастера и окна берутся оттуда, а запись создаётся в Altegio."),  # crm, altegio
    ]},
]


VOICE_CARD = "Понимает голосовые"


@router.get("/vozmozhnosti")
def features(request: Request):
    """Voice messages are heard only where the server has a speech-to-text account (joop/voice.py, STT_PROVIDER): without
    it they go to the team, and the page says so among what Joop does not do yet, instead of promising them."""
    s = _settings(request)
    voice = bool(s.stt_provider and s.stt_api_key)
    groups = FEATURE_GROUPS if voice else [
        {**g, "cards": [c for c in g["cards"] if c[0] != VOICE_CARD]} for g in FEATURE_GROUPS]
    return _site(request, "site_features.html", groups=groups, voice=voice, price=s.price_som, trial_days=s.trial_days,
                 signup=s.signup_enabled)


@router.get("/privacy")
def privacy(request: Request):
    from .. import offsite

    s = _settings(request)
    return _site(request, "site_privacy.html", updated="20.11.2026", model_processor=s.model_processor,
                 offsite_backup=offsite.ready(s))


@router.get("/data-deletion")
def data_deletion(request: Request):
    return _site(request, "site_deletion.html")


@router.get("/login")
def login_form(request: Request):
    return _render(request, "login.html", "login")


# Failed logins: (count, first failure time) per "name|address" and per "name|*". In memory: one process
# serves the panel. Keyed by address too, so a stranger cannot lock a company out by mistyping its login.
LOGIN_MAX_FAILS = 5
LOGIN_LOCK_SECONDS = 15 * 60
_login_fails: dict[str, tuple[int, float]] = {}


def _login_locked(key: str, now: float) -> bool:
    count, first = _login_fails.get(key, (0, now))
    if now - first > LOGIN_LOCK_SECONDS:
        _login_fails.pop(key, None)
        return False
    return count >= LOGIN_MAX_FAILS


def _login_failed(key: str, now: float) -> None:
    count, first = _login_fails.get(key, (0, now))
    if now - first > LOGIN_LOCK_SECONDS:
        count, first = 0, now
    _login_fails[key] = (count + 1, first)


LOGIN_MAX_FAILS_PER_NAME = 50  # from all addresses together: bounds guessing spread over many addresses
LOGIN_MAX_FAILS_PER_ADDRESS = 30  # from one address over all names: bounds guessing through many spellings of a login
LOGIN_FAILS_KEPT = 20_000  # counters in memory; the oldest go first


def client_ip(request: Request) -> str:
    """The visitor's address. Behind Caddy it is the last X-Forwarded-For entry (added by Caddy itself)."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else ""


def throttled(name: str, request: Request, now: float, known: bool = False) -> bool:
    """Too many failures for this name from this address, for this name overall, or from this address overall.

    `known`: this browser has logged in to this account before (KNOWN_COOKIE). The cap for the name overall is then
    skipped, so guessing from many other addresses cannot lock the owner out of their own panel; the caps for this
    address still apply."""
    caps = [(f"*|{client_ip(request)}", LOGIN_MAX_FAILS_PER_ADDRESS)]
    if not known:
        caps.append((f"{name}|*", LOGIN_MAX_FAILS_PER_NAME))
    for key, limit in caps:
        count, first = _login_fails.get(key, (0, now))
        if now - first <= LOGIN_LOCK_SECONDS and count >= limit:
            return True
    return _login_locked(f"{name}|{client_ip(request)}", now)


def record_failure(name: str, request: Request, now: float) -> None:
    if len(_login_fails) >= LOGIN_FAILS_KEPT:  # a flood of made-up names must not grow memory without end
        for old in sorted(_login_fails, key=lambda k: _login_fails[k][1])[: LOGIN_FAILS_KEPT // 10]:
            _login_fails.pop(old, None)
    _login_failed(f"{name}|{client_ip(request)}", now)
    _login_failed(f"{name}|*", now)
    _login_failed(f"*|{client_ip(request)}", now)


def login_key(business: Business | None, company: str, person: str) -> str:
    """The throttle key of the account a login reaches, not of the text typed: «0555-123-456.» and «0555123456»
    reach one company through its phone and share one counter."""
    who = f"b{business.id}" if business is not None else f"?{company}"
    return f"{who}/{person}" if person else who


KNOWN_COOKIE = "joop_known"
KNOWN_DAYS = 90
KNOWN_KEPT = 5  # accounts one browser remembers


def _known_serializer(request: Request) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(_settings(request).session_secret, salt="known-login")


def known_keys(request: Request, signed: str) -> list[str]:
    """Accounts (login_key) a browser or an app has logged in to: signed, so a guesser cannot write one himself."""
    if not signed:
        return []
    try:
        keys = _known_serializer(request).loads(signed, max_age=KNOWN_DAYS * 24 * 3600)
    except BadSignature:
        return []
    return [k for k in keys if isinstance(k, str)] if isinstance(keys, list) else []


def known_token(request: Request, signed: str, key: str) -> str:
    """The signed list with `key` first, the newest KNOWN_KEPT kept: for the cookie and for the app."""
    keys = [key] + [k for k in known_keys(request, signed) if k != key]
    return _known_serializer(request).dumps(keys[:KNOWN_KEPT])


def known_entry(key: str, business: Business | None, account: PanelUser | None) -> str:
    """One account in a known note, tied to its current password: a new password ends the note's effect, as it ends
    sessions and app tokens."""
    if business is None:
        return ""
    return f"{key}#{(account.password_hash if account is not None else business.admin_password_hash)[-16:]}"


def known_logins(request: Request) -> list[str]:
    return known_keys(request, request.cookies.get(KNOWN_COOKIE, ""))


def remember_login(request: Request, response: RedirectResponse, key: str) -> None:
    response.set_cookie(KNOWN_COOKIE, known_token(request, request.cookies.get(KNOWN_COOKIE, ""), key),
                        max_age=KNOWN_DAYS * 24 * 3600, httponly=True, samesite="lax", secure=_settings(request).secure_cookies)


def owner_mark(business: Business) -> str:
    """Kept in an owner's session: a new company password ends the sessions opened with the old one."""
    return business.admin_password_hash[-16:]


def _by_phone(s: Session, text: str) -> Business | None:
    """An owner who forgot the generated login can type the phone from sign-up; only a phone of exactly one company."""
    phone = normalize_phone(text)
    if not phone:
        return None
    found = [b for b in s.exec(select(Business).where(Business.phone != "")).all() if normalize_phone(b.phone) == phone]
    return found[0] if len(found) == 1 else None


@router.post("/login")
def login(request: Request, slug: str = Form(""), password: str = Form(""), user: str = Form(""), csrf: str = Form("")):
    """The company password logs in the owner; a staff member adds their own login (PanelUser)."""
    _check_csrf(request, csrf)
    company, person, now = slug.strip().lower(), user.strip().lower(), time_module.time()
    with new_session() as s:
        business = s.exec(select(Business).where(Business.slug == company)).first() or _by_phone(s, company)
        key = login_key(business, company, person)
        account = None
        if business is not None and person:
            account = s.exec(select(PanelUser).where(PanelUser.business_id == business.id, PanelUser.login == person,
                                                     PanelUser.active == True)).first()  # noqa: E712
        entry = known_entry(key, business, account) if business is not None and (account is not None or not person) else ""
        if throttled(key, request, now, known=bool(entry) and entry in known_logins(request)):
            _flash(request, "Слишком много неудачных попыток. Попробуйте через 15 минут.", "error")
            return _back("/login")
        if business is not None and person:
            ok = account is not None and verify_password(password, account.password_hash)
        else:
            ok = business is not None and verify_password(password, business.admin_password_hash)
        if not ok:
            record_failure(key, request, now)
            _flash(request, "Неверный логин или пароль.", "error")
            return _back("/login")
        _login_fails.pop(f"{key}|{client_ip(request)}", None)
        request.session.clear()
        request.session["bid"] = business.id
        request.session["opw"] = owner_mark(business)
        if account is not None:
            request.session["uid"], request.session["who"] = account.id, account.name
            request.session["master"] = bool(account.staff_id) and get_pack(business.niche).ties_logins
            request.session["pw"] = account.password_hash[-16:]
            account.last_login_at = utcnow()
            s.add(account)
            s.commit()
    response = _back("/panel")
    remember_login(request, response, entry)
    return response


@router.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    _check_csrf(request, csrf)
    request.session.clear()
    return _back("/login")


# --- dashboard -------------------------------------------------------------------------------------


@router.post("/panel/example/ok")
def example_ok(request: Request, csrf: str = Form("")):
    """The owner checked: the rows that still equal the sign-up example are the business's real prices and answers.
    Not its address, phone and description: the demo marks them as its own («(демо-адрес)», «555 000 …»), so they are
    cleared instead of confirmed, and the launch checklist asks for the business's own."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        before = len(free_plan.active_staff(s, b.id))
        cleared = samples.example_contact_words(b)
        for field in samples.example_contacts(b):
            setattr(b, field, "")
        b.example_ok = True
        s.add(b)
        s.flush()
        if free_plan.breaks_plan(s, b.id, before):  # the example's masters would become several real ones and the AI would stop
            s.rollback()
            _flash(request, free_plan.too_many_example(b.niche), "error")
            return _back("/panel")
        s.commit()
    _flash(request, "Готово: эти данные считаются вашими, предупреждение больше не показывается."
                    + (f" {', '.join(cleared).capitalize()} из примера убраны — впишите свои в «Настройках»." if cleared else ""))
    return _back("/panel")


def ai_state(s: Session, b: Business, now: datetime, can_answer: bool) -> str:
    """Do customers get the AI's answers right now? "ok", or the one thing that stops them: "off" (the owner's
    switch), "stopped" (the subscription), "down" (the model itself: the server cannot call it at all — `can_answer`:
    Runtime.can_answer, a server without its model key — or it keeps failing for everyone, joop/health.py; the
    provider's own words go to the founder only). The panel's chip and the app's line say it in their own words."""
    if not b.bot_enabled:
        return "off"
    if not billing.access_ok(s, b.id, now):
        return "stopped"
    if not can_answer or model_health.status(s, now).down:
        return "down"
    return "ok"


def ai_chip(s: Session, b: Business, now: datetime, can_answer: bool) -> tuple[str, str, str]:
    """The dashboard's first chip, from ai_state: (class, words, a line for under the chips). On "stopped" the banner
    on top of the page says why and how to pay."""
    state = ai_state(s, b, now, can_answer)
    if state == "down" and not can_answer:  # not a failure: this server was started without its model key
        return ("warn", "ИИ сейчас не отвечает", (
            "У этого сервера нет ключа модели ИИ, поэтому ИИ не отвечает; всё остальное работает. Клиенты получают ответ "
            "«Извините, сейчас не получается ответить», а их сообщения приходят вам как заявки. Ключ задаёт тот, кто "
            "запускает сервер: при показе на своём компьютере — при запуске demo.command."))
    return {
        "off": ("warn", "ИИ выключен", ""),
        "stopped": ("warn", "ИИ остановлен", ""),
        "down": ("warn", "ИИ сейчас не отвечает", (
            "Сбой на стороне сервиса: клиенты получают ответ «Извините, сейчас не получается ответить», а их сообщения "
            "приходят вам как заявки. Ответьте на них сами, пока ИИ не вернётся.")),
        "ok": ("ok", "ИИ отвечает", ""),
    }[state]


@router.get("/panel")
def dashboard(request: Request):
    with new_session() as s:
        b = _business(s, request)
        if _staff_scope(s, request):
            return RedirectResponse("/panel/bookings", status_code=303)  # the dashboard is the whole business's
        now = utcnow()
        now_local = _now_local(b)
        upcoming = s.exec(
            select(Booking)
            .where(Booking.business_id == b.id, Booking.status == "booked", Booking.start >= now_local - timedelta(hours=1))
            .order_by(Booking.start)
            .limit(10)
        ).all()
        arrivals = s.exec(  # a hotel's upcoming stays (joop/stays.py)
            select(Stay).where(Stay.business_id == b.id, Stay.status == "booked", Stay.check_out > now_local.date())
            .order_by(Stay.check_in, Stay.id).limit(10)
        ).all() if get_pack(b.niche).has("stay") else []
        pack = get_pack(b.niche)
        recent_orders = s.exec(  # a shop without bookings (wholesale, florist…): its latest orders instead
            select(Order).where(Order.business_id == b.id, Order.status != "cancelled").order_by(Order.id.desc()).limit(10)
        ).all() if pack.orders_first else []
        leads = s.exec(
            select(Lead).where(Lead.business_id == b.id, Lead.status == "new").order_by(Lead.id.desc()).limit(10)
        ).all()
        counts = {
            "services": s.exec(select(func.count()).select_from(Service).where(Service.business_id == b.id)).one(),
            "staff": s.exec(
                select(func.count()).select_from(Staff).where(Staff.business_id == b.id, Staff.active == True)  # noqa: E712
            ).one(),
            "free_slots": s.exec(
                select(func.count()).select_from(Slot).where(  # the sign-up example's people's times are nobody's
                    Slot.business_id == b.id, Slot.status == "free", Slot.start > now_local,
                    Slot.staff_id.not_in(samples.example_staff_ids(s, b) or {0}),
                    Slot.staff_id.in_(select(Staff.id).where(Staff.business_id == b.id, Staff.active == True)),  # noqa: E712
                )
            ).one(),
        }
        example = samples.left(s, b)
        from .saas import checklist, next_step  # the same «Запуск» as /panel/setup: one truth about what is left

        steps = checklist(s, b, now)
        nxt = next_step(steps)
        if nxt and nxt["href"].startswith("#"):  # an anchor on /panel/setup (the token form): from here, go there
            nxt = {**nxt, "href": "/panel/setup" + nxt["href"], "hint": nxt["hint"].replace(" ниже.", " на странице «Запуск».")}
        return _render(
            request,
            "dashboard.html",
            "dashboard",
            b,
            launch={"done": sum(1 for i in steps if i["done"]), "total": len(steps), "next": nxt},
            s14=activity(s, b.id, now - timedelta(days=14)),
            s1=activity(s, b.id, now - timedelta(hours=24)),
            hours=(hours := by_hour(s, b.id, now - timedelta(days=14), b.timezone)),
            hour_bars=hour_bars(hours),
            upcoming=upcoming,
            arrivals=arrivals,
            recent_orders=recent_orders,
            leads=leads,
            tests={"booking": made_in_test(s, b.id, upcoming), "stay": made_in_test(s, b.id, arrivals),
                   "order": made_in_test(s, b.id, recent_orders), "lead": made_in_test(s, b.id, leads)},
            counts=counts,
            example=example,
            ai=ai_chip(s, b, now, _rt(request).can_answer),
            admins=len(alert_chats(b)),
            holiday=holidays.upcoming(now_local.date(), b.closed_dates, b.days_off) if b.closed_dates or not samples.hours_are_example(b) else None,
            channels=[
                ("Telegram", bool(b.telegram_bot_token)),
                ("WhatsApp", bool(b.wa_phone_number_id and b.wa_access_token)),
                ("Instagram", bool(b.ig_account_id and b.ig_access_token)),
            ],
            channel_names=CHANNEL_NAMES,
        )


# --- price list, staff, FAQ --------------------------------------------------------------------------


ALTEGIO_PRICES = "Прайс берётся из Altegio: {what} там — Joop подхватит изменения сам."


@router.get("/panel/services")
def services_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        rows = s.exec(select(Service).where(Service.business_id == b.id).order_by(Service.sort, Service.id)).all()
        example = samples.hidden_from_customers(s, b, "panel").services  # rows still exactly the sign-up example
        return _render(request, "services.html", "services", b, rows=rows, example=example,
                       altegio=bool(b.altegio_location_id))


def _delete_service(s: Session, item: Service) -> None:
    stock.delete_item(s, item)


@router.post("/panel/services/example/delete")
def services_example_delete(request: Request, csrf: str = Form("")):
    """Remove every price-list row that is still exactly the sign-up example, in one go."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        ids = samples.hidden_from_customers(s, b, "panel").services
        for item in s.exec(select(Service).where(Service.business_id == b.id, Service.id.in_(ids))).all() if ids else []:
            _delete_service(s, item)
        s.commit()
        _flash(request, f"Пример удалён: {len(ids)}. Добавьте свои услуги с ценами ниже или «Заполнить из текста»." if ids else "Примера в прайсе нет.")
    return _back("/panel/services")


@router.post("/panel/services")
def service_add(
    request: Request, name: str = Form(""), name_ky: str = Form(""), price: str = Form(""), note: str = Form(""), csrf: str = Form("")
):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        if b.altegio_location_id:  # the next sync would switch a typed row off: the app refuses it too
            _flash(request, ALTEGIO_PRICES.format(what="добавьте услугу"), "error")
            return _back("/panel/services")
        if name.strip():
            last = s.exec(select(func.max(Service.sort)).where(Service.business_id == b.id)).one() or 0
            s.add(Service(business_id=b.id, name=name.strip(), name_ky=name_ky.strip(), price=price.strip(),
                          price_value=parse_price(price), note=note.strip(), sort=last + 1))
            s.commit()
            _flash(request, "Услуга добавлена.")
    return _back("/panel/services")


@router.post("/panel/services/upsell")
async def services_upsell(request: Request):
    """Per service, the add-on the AI offers right after a booking (joop/upsell.py)."""
    form = await request.form()
    return await run_in_threadpool(_services_upsell, request, form)


def _services_upsell(request: Request, form):
    """In a worker thread: it writes to the database, and a write waits while another holds SQLite's lock. On the event
    loop that wait froze every request (tests/test_event_loop.py)."""
    _check_csrf(request, str(form.get("csrf", "")))
    with new_session() as s:
        b = _business(s, request)
        services = s.exec(select(Service).where(Service.business_id == b.id)).all()
        priced = {sv.id for sv in services if sv.price_value}
        for sv in services:
            key = f"upsell_{sv.id}"
            if key not in form:
                continue
            try:
                chosen = int(str(form.get(key) or 0))
            except ValueError:
                chosen = 0
            sv.upsell_id = chosen if chosen in priced and chosen != sv.id else 0
            s.add(sv)
        s.commit()
    _flash(request, "Сохранено. После записи ИИ предложит выбранную услугу одной строкой.")
    return _back("/panel/services")


@router.post("/panel/services/{item_id}")
def service_update(
    request: Request,
    item_id: int,
    name: str = Form(""),
    name_ky: str = Form(""),
    price: str = Form(""),
    note: str = Form(""),
    available: str = Form(""),
    csrf: str = Form(""),
):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        row = _own(s, Service, item_id, b.id)
        if b.altegio_location_id:
            # Altegio's sync rewrites the name, the price, the comment and the stop-list; the Kyrgyz name is Joop's own
            if row.external_id:
                row.name_ky = name_ky.strip()
                s.add(row)
                s.commit()
                _flash(request, "Кыргызское название сохранено. " + ALTEGIO_PRICES.format(what="цены и услуги меняйте"))
            else:
                _flash(request, ALTEGIO_PRICES.format(what="добавьте услугу") + " Эту строку ИИ не использует — её можно удалить.",
                       "error")
            return _back("/panel/services")
        if name.strip():
            row.name, row.name_ky, row.price, row.note = name.strip(), name_ky.strip(), price.strip(), note.strip()
            row.price_value = parse_price(row.price)
            row.available = bool(available)
            s.add(row)
            s.commit()
            _flash(request, "Сохранено.")
    return _back("/panel/services")


@router.post("/panel/services/{item_id}/delete")
def service_delete(request: Request, item_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        item = _own(s, Service, item_id, b.id)
        if b.altegio_location_id and item.external_id:  # the next sync would bring it back
            _flash(request, ALTEGIO_PRICES.format(what="снимите услугу"), "error")
            return _back("/panel/services")
        _delete_service(s, item)
        s.commit()
        _flash(request, "Услуга удалена.")
    return _back("/panel/services")


@router.get("/panel/staff")
def staff_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        rows = s.exec(select(Staff).where(Staff.business_id == b.id, Staff.active == True).order_by(Staff.id)).all()  # noqa: E712
        return _render(request, "staff.html", "staff", b, rows=rows, example=samples.hidden_from_customers(s, b, "panel").staff)


def _retire_staff(s: Session, business_id: int, row: Staff) -> None:
    row.active = False  # kept for booking history
    s.add(row)
    for user in s.exec(select(PanelUser).where(PanelUser.business_id == business_id, PanelUser.staff_id == row.id)).all():
        user.active = False  # her own login goes with her
        s.add(user)
    drop_slots(s, list(s.exec(select(Slot).where(Slot.staff_id == row.id, Slot.status.in_(["free", CLOSED]), Slot.taken == 0)).all()))


@router.post("/panel/staff/example/delete")
def staff_example_delete(request: Request, csrf: str = Form("")):
    """Retire every person who is still exactly the sign-up example, with their free times."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        ids = samples.hidden_from_customers(s, b, "panel").staff
        for row in s.exec(select(Staff).where(Staff.business_id == b.id, Staff.id.in_(ids))).all() if ids else []:
            _retire_staff(s, b.id, row)
        s.commit()
        _flash(request, f"Пример удалён: {len(ids)}, с их свободными окнами. Добавьте своих ниже." if ids else "Примера здесь нет.")
    return _back("/panel/staff")


@router.post("/panel/staff")
def staff_add(
    request: Request, name: str = Form(""), role: str = Form(""), handles: str = Form(""), capacity: int = Form(0),
    group_size: int = Form(0), csrf: str = Form("")
):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        if name.strip() and free_plan.is_free(billing.get_subscription(s, b.id)) and len(free_plan.active_staff(s, b.id)) >= free_plan.MAX_STAFF:
            _flash(request, free_plan.too_many(b.niche), "error")  # the free plan is for one master
            return _back("/panel/staff")
        if name.strip():
            s.add(Staff(business_id=b.id, name=name.strip(), role=role.strip(), handles=handles.strip(), capacity=max(0, capacity),
                        group_size=max(0, min(group_size, 500))))
            s.commit()
            _flash(request, "Специалист добавлен. Теперь создайте для него окна записи.")
    return _back("/panel/staff")


@router.post("/panel/staff/{item_id}")
def staff_update(
    request: Request, item_id: int, name: str = Form(""), role: str = Form(""), handles: str = Form(""), capacity: int = Form(0),
    group_size: int = Form(0), csrf: str = Form("")
):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        row = _own(s, Staff, item_id, b.id)
        if name.strip():
            before = len(free_plan.active_staff(s, b.id))
            row.name, row.role, row.handles = name.strip(), role.strip(), handles.strip()
            row.capacity = max(0, capacity)
            group_size = max(0, min(group_size, 500))
            if group_size != row.group_size:
                row.group_size = group_size
                resize_group(s, row.id, group_size, _now_local(b))
            s.add(row)
            s.flush()
            # an example person turned into a second real one, by any field: seats and group size count too
            if free_plan.breaks_plan(s, b.id, before):
                s.rollback()
                _flash(request, free_plan.too_many(b.niche), "error")
                return _back("/panel/staff")
            s.commit()
            _flash(request, "Сохранено.")
    return _back("/panel/staff")


@router.post("/panel/staff/{item_id}/delete")
def staff_delete(request: Request, item_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        _retire_staff(s, b.id, _own(s, Staff, item_id, b.id))
        s.commit()
        _flash(request, "Специалист убран, его свободные окна удалены. Существующие записи остались.")
    return _back("/panel/staff")


@router.get("/panel/faq")
def faq_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        rows = s.exec(select(Faq).where(Faq.business_id == b.id).order_by(Faq.id)).all()
        gaps = open_gaps(s, b, utcnow())
        return _render(request, "faq.html", "faq", b, rows=rows, gaps=gaps, example=samples.hidden_from_customers(s, b, "panel").faq,
                       review=weekly_review.pending(s, b, utcnow()), channel_names=CHANNEL_NAMES,
                       review_left_without=weekly_review.left_without(get_pack(b.niche)))


@router.post("/panel/faq/review/{conversation_id}")
def faq_review(request: Request, conversation_id: int, question: str = Form(""), question_ky: str = Form(""),
               answer: str = Form(""), action: str = Form(""), csrf: str = Form("")):
    """«Разбор недели»: how the AI should have answered becomes an entry of «Вопросы», or the dialogue was fine."""
    _check_csrf(request, csrf)
    teach = action != "ok"
    if teach and not (question.strip() and answer.strip()):
        _flash(request, "Напишите вопрос и ответ — или нажмите «Всё верно».", "error")
        return _back("/panel/faq#review")
    with new_session() as s:
        b = _business(s, request)
        if not weekly_review.check(s, b, conversation_id, utcnow(), question if teach else "", answer if teach else "",
                                   question_ky if teach else ""):
            raise HTTPException(status_code=404)
        s.commit()
    _flash(request, "Ответ добавлен в частые вопросы: следующему клиенту ИИ ответит так." if teach else "Отмечено: здесь ИИ ответил верно.")
    return _back("/panel/faq#review")


@router.post("/panel/faq/example/delete")
def faq_example_delete(request: Request, csrf: str = Form("")):
    """Remove every answer that is still exactly the sign-up example."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        ids = samples.hidden_from_customers(s, b, "panel").faq
        for row in s.exec(select(Faq).where(Faq.business_id == b.id, Faq.id.in_(ids))).all() if ids else []:
            s.delete(row)
        s.commit()
        _flash(request, f"Пример удалён: {len(ids)}. Добавьте свои ответы ниже." if ids else "Примера здесь нет.")
    return _back("/panel/faq")


@router.post("/panel/faq")
def faq_add(request: Request, question: str = Form(""), question_ky: str = Form(""), answer: str = Form(""),
            lead_id: int = Form(0), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        if question.strip() and answer.strip():
            lead = s.get(Lead, lead_id) if lead_id else None
            source = lead.id if lead is not None and lead.business_id == b.id else None
            s.add(Faq(business_id=b.id, question=question.strip(), question_ky=question_ky.strip()[:300], answer=answer.strip(),
                      source_lead_id=source))
            s.commit()
            _flash(request, "Вопрос добавлен.")
    return _back("/panel/faq")


@router.post("/panel/faq/{item_id}")
def faq_update(request: Request, item_id: int, question: str = Form(""), question_ky: str = Form(""), answer: str = Form(""),
               csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        row = _own(s, Faq, item_id, b.id)
        if question.strip() and answer.strip():
            row.question, row.question_ky, row.answer = question.strip(), question_ky.strip()[:300], answer.strip()
            s.add(row)
            s.commit()
            _flash(request, "Сохранено.")
    return _back("/panel/faq")


KY_FILLS_PER_DAY = 10
_ky_fills: dict[int, list[float]] = {}


@router.post("/panel/kyrgyz/fill")
def kyrgyz_fill(request: Request, back: str = Form("services"), csrf: str = Form("")):
    """The AI fills empty Kyrgyz names and questions; the owner checks them on the page."""
    from .. import kyrgyz

    _check_csrf(request, csrf)
    target = "/panel/faq" if back == "faq" else "/panel/services"
    now_s = time_module.time()
    with new_session() as s:
        b = _business(s, request)
        recent = [t for t in _ky_fills.get(b.id, []) if now_s - t < 86400]
        if len(recent) >= KY_FILLS_PER_DAY:
            _flash(request, "Автозаполнение можно запускать до 10 раз в сутки. Остальное заполните вручную.", "error")
            return _back(target)
        _ky_fills[b.id] = recent + [now_s]
        result = kyrgyz.fill_missing(s, b, _rt(request).get_llm())
        s.commit()
    if result.failed:
        _flash(request, "ИИ сейчас не смог предложить перевод. Попробуйте через минуту.", "error")
    elif result.filled == 0 and result.skipped == 0:
        _flash(request, "Все кыргызские поля уже заполнены.")
    else:
        text = f"ИИ заполнил кыргызских вариантов: {result.filled}. Проверьте их и исправьте, если что-то звучит не так."
        if result.skipped:
            text += f" Не получилось: {result.skipped} — заполните вручную."
        if result.left:
            text += f" Осталось ещё {result.left} — нажмите кнопку снова."
        _flash(request, text)
    return _back(target)


@router.post("/panel/faq/{item_id}/delete")
def faq_delete(request: Request, item_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        s.delete(_own(s, Faq, item_id, b.id))
        s.commit()
        _flash(request, "Вопрос удалён.")
    return _back("/panel/faq")


# --- slots and bookings ------------------------------------------------------------------------------


@router.get("/panel/slots")
def slots_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        now_local = _now_local(b)
        staff = s.exec(select(Staff).where(Staff.business_id == b.id, Staff.active == True).order_by(Staff.id)).all()  # noqa: E712
        names = {m.id: m.name for m in staff}
        rows = s.exec(
            select(Slot)
            .where(Slot.business_id == b.id, Slot.start >= now_local.replace(hour=0, minute=0, second=0, microsecond=0), Slot.start < now_local + timedelta(days=21))
            .order_by(Slot.start, Slot.staff_id)
        ).all()
        booked = {
            bk.slot_id: bk
            for bk in s.exec(
                select(Booking).where(Booking.business_id == b.id, Booking.status == "booked", Booking.slot_id.in_([r.id for r in rows] or [0]))
            ).all()
        }
        # day label -> staff name -> [(slot, booking)]; dicts keep insertion order (sorted by time)
        grouped: dict[str, dict[str, list]] = {}
        for slot in rows:
            if slot.staff_id not in names:
                continue
            per_day = grouped.setdefault(fmt_date_long(slot.start), {})
            per_day.setdefault(names[slot.staff_id], []).append((slot, booked.get(slot.id)))
        days = [(label, sorted(per_staff.items())) for label, per_staff in grouped.items()]
        today = now_local.date()
        return _render(
            request,
            "slots.html",
            "slots",
            b,
            staff=staff,
            days=days,
            today=today.isoformat(),
            week=(today + timedelta(days=7)).isoformat(),
            now=now_local.replace(tzinfo=None),
            work_start=b.work_start,
            work_end=b.work_end,
        )


@router.post("/panel/slots/add")
def slots_add(request: Request, staff_id: int = Form(...), day: str = Form(""), times: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        _own(s, Staff, staff_id, b.id)
        parsed_day, parsed_times = _parse_date(day), parse_times(times)
        if parsed_day is None or not parsed_times:
            _flash(request, "Укажите дату и время, например: 10:00, 11:30, 15:00.", "error")
            return _back("/panel/slots")
        created = add_slots(s, b, staff_id, parsed_day, parsed_times)
        s.commit()
        _flash(request, f"Добавлено окон: {created}.")
    return _back("/panel/slots")


@router.post("/panel/slots/generate")
def slots_generate(
    request: Request,
    staff_id: int = Form(...),
    date_from: str = Form(""),
    date_to: str = Form(""),
    start: str = Form("09:00"),
    end: str = Form("18:00"),
    step: int = Form(60),
    csrf: str = Form(""),
):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        _own(s, Staff, staff_id, b.id)
        d_from, d_to = _parse_date(date_from), _parse_date(date_to)
        t_start, t_end = parse_hhmm(start), parse_hhmm(end)
        if not (d_from and d_to and t_start and t_end) or d_to < d_from or t_end <= t_start:
            _flash(request, "Проверьте даты и часы: конец должен быть позже начала.", "error")
            return _back("/panel/slots")
        created = generate_slots(s, b, staff_id, d_from, d_to, t_start, t_end, max(10, min(step, 480)))
        s.commit()
        _flash(request, f"Создано окон: {created}. Выходные дни пропущены.")
    return _back("/panel/slots")


@router.post("/panel/slots/{item_id}/toggle")
def slot_toggle(request: Request, item_id: int, csrf: str = Form("")):
    """Free <-> busy without a booking, e.g. a patient who booked by phone."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        slot = _own(s, Slot, item_id, b.id)
        member = s.get(Staff, slot.staff_id)
        if slot.status == CLOSED or schedule.from_altegio(b, member):
            changed = (schedule.reopen(s, _rt(request), b, member, [slot], _now_local(b), utcnow()) if slot.status == CLOSED
                       else schedule.close(s, b, member, [slot], _now_local(b)))  # the Altegio refusal
            if changed.problem:
                _flash(request, changed.problem, "error")
                return _back("/panel/slots")
            s.commit()
            if changed.offered:
                _flash(request, f"Время предложено клиентам из листа ожидания: {changed.offered}.")
            return _back("/panel/slots")
        active = s.exec(select(Booking).where(Booking.slot_id == slot.id, Booking.status == "booked")).first()
        if active:
            _flash(request, "На это время есть запись. Отмените её на странице «Записи».", "error")
        else:
            slot.status = "booked" if slot.status == "free" else "free"
            s.add(slot)
            s.flush()
            told = waitlist.offer_freed_slot(s, _rt(request), b, slot, utcnow()) if slot.status == "free" else 0
            s.commit()
            if told:
                _flash(request, f"Время предложено клиентам из листа ожидания: {told}.")
    return _back("/panel/slots")


@router.post("/panel/slots/day")
def slots_day(request: Request, staff_id: int = Form(...), day: str = Form(""), action: str = Form("close"),
              csrf: str = Form("")):
    """Close a person's whole day (ill, on leave) or open it again (joop/schedule.py)."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        member = _own(s, Staff, staff_id, b.id)
        chosen = _parse_date(day)
        if chosen is None or abs((chosen - _now_local(b).date()).days) > 3 * 366:  # 9999-12-31 + 1 day overflows
            raise HTTPException(status_code=400)
        rows = list(s.exec(select(Slot).where(Slot.staff_id == member.id, Slot.start >= datetime.combine(chosen, time.min),
                                              Slot.start < datetime.combine(chosen + timedelta(days=1), time.min))).all())
        now_local = _now_local(b)
        changed = (schedule.reopen(s, _rt(request), b, member, rows, now_local, utcnow()) if action == "open"
                   else schedule.close(s, b, member, rows, now_local))
        if changed.problem:
            _flash(request, changed.problem, "error")
            return _back("/panel/slots")
        s.commit()
        when = f"{member.name}, {chosen:%d.%m}"
        if action == "open":
            _flash(request, f"Открыто времени: {changed.count} ({when})."
                   + (f" Предложено клиентам из листа ожидания: {changed.offered}." if changed.offered else ""))
        else:
            left = "; ".join(f"{x.start:%H:%M} {x.customer_name or 'клиент'}" for x in changed.bookings)
            _flash(request, f"Закрыто времени: {changed.count} ({when}). ИИ не будет записывать на этот день."
                   + (f" Остались записи: {left} — перенесите или отмените их на странице «Записи», клиенты ещё не знают."
                      if left else ""), "error" if left else "ok")
    return _back("/panel/slots")


@router.post("/panel/slots/{item_id}/delete")
def slot_delete(request: Request, item_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        slot = _own(s, Slot, item_id, b.id)
        if s.exec(select(Booking).where(Booking.slot_id == slot.id, Booking.status == "booked")).first():
            _flash(request, "Окно с записью удалить нельзя, сначала отмените запись.", "error")
        else:  # a cancelled booking does not hold the time
            drop_slots(s, [slot])
            s.commit()
    return _back("/panel/slots")


@router.get("/panel/bookings")
def bookings_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        today = datetime.combine(_now_local(b).date(), time.min)
        mine = _staff_scope(s, request)
        own = [Booking.staff_id == mine] if mine else []  # a master's login sees her own bookings only
        upcoming = s.exec(
            select(Booking).where(Booking.business_id == b.id, Booking.start >= today, *own).order_by(Booking.start)
        ).all()
        past = s.exec(
            select(Booking)
            .where(Booking.business_id == b.id, Booking.start < today, Booking.start >= today - timedelta(days=30), *own)
            .order_by(Booking.start.desc())
        ).all()
        waiting = s.exec(select(WaitlistEntry).where(WaitlistEntry.business_id == b.id,
                                                     WaitlistEntry.status.in_(["waiting", "notified"]),
                                                     WaitlistEntry.created_at >= utcnow() - waitlist.KEEP)
                         .order_by(WaitlistEntry.created_at)).all()
        if own:
            waiting = []  # the waiting list is the whole business's customers, not a master's
        now_local = _now_local(b)
        movable = {x.id for x in upcoming if not move_blocked(x, now_local)}  # «Перенести»: visits that have not happened
        return _render(request, "bookings.html", "bookings", b, upcoming=upcoming, past=past, channel_names=CHANNEL_NAMES,
                       waiting=waiting, movable=movable)


@router.post("/panel/waitlist/{item_id}/remove")
def waitlist_remove(request: Request, item_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        entry = _own(s, WaitlistEntry, item_id, b.id)
        entry.status = "cancelled"
        s.add(entry)
        s.commit()
    return _back("/panel/bookings#waitlist")


@router.post("/panel/bookings/{item_id}/cancel")
def booking_cancel(request: Request, item_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        booking = _own_booking(s, request, item_id, b.id)
        if cancel_blocked(booking):
            _flash(request, cancel_blocked(booking), "error")
            return _back("/panel/bookings")
        done = cancel_booking(s, _rt(request), b, booking)
        if done is not None:
            s.commit()
            what = "Бронь" if get_pack(b.niche).books_places else "Запись"  # a table or a room, as the customer is told
            _flash(request, f"{what} отменена, время снова свободно."
                   + (" Клиенту написали в чат." if done.told else "")
                   + (" Сообщите клиенту сами: написать ему из Joop сейчас нельзя." if done.tell_yourself else "")
                   + (f" Время предложено клиентам из листа ожидания: {done.offered}." if done.offered else ""))
    return _back("/panel/bookings")


def cancel_booking(s: Session, rt: Runtime, b: Business, booking: Booking) -> Cancelled | None:
    """Cancel a booked visit, free its time and tell the customer in their chat where the channel allows it (as a
    move is told); the panel and the mobile app share it. The caller checked cancel_blocked.

    None when the booking was not active. The waiting list hears of the time first, as after a move: the customer's
    message commits and may wait seconds on the messenger, and a time taken meanwhile must not be offered. The caller
    commits.
    """
    done, slot = cancel_core(s, booking)
    if not done:
        return None
    now_utc, now_local = utcnow(), _now_local(b)
    offered = waitlist.offer_freed_slot(s, rt, b, slot, now_utc) if slot is not None else 0
    told = tell_cancelled(s, rt, b, booking, now_local, now_utc)
    tell_yourself = not told and booking.start > now_local
    return Cancelled(offered, told, tell_yourself, staff_cancel_message(s, b, booking) if tell_yourself else "")


MOVE_DAYS_AHEAD = 366  # how far the time picker goes; slots are not made further than that


@router.get("/panel/bookings/{item_id}/move")
def booking_move_page(request: Request, item_id: int, day: str = ""):
    """Pick another free time for a booking: the customer asked for an hour later (joop/reschedule.py)."""
    with new_session() as s:
        b = _business(s, request)
        booking = _own_booking(s, request, item_id, b.id)
        now_local = _now_local(b)
        if move_blocked(booking, now_local):
            _flash(request, move_blocked(booking, now_local), "error")
            return _back("/panel/bookings")
        today = now_local.date()
        chosen = min(max(_parse_date(day) or booking.start.date(), today), today + timedelta(days=MOVE_DAYS_AHEAD))
        by_staff: dict[str, list[Slot]] = {}
        mine = _staff_scope(s, request)  # a master picks among her own times
        for slot, member in free_on_day(s, b.id, chosen, now_local, staff_id=mine,
                                        exclude_staff=samples.example_staff_ids(s, b)):
            if slot.id != booking.slot_id and not schedule.from_altegio(b, member):  # same time / Altegio's own schedule: not offered
                by_staff.setdefault(member.name, []).append(slot)
        by_staff = dict(sorted(by_staff.items()))  # the same order of people on every day
        return _render(request, "booking_move.html", "bookings", b, booking=booking, chosen=chosen, by_staff=by_staff,
                       weekday=WEEKDAYS_SHORT[chosen.weekday()], seats_left=seats_left, master=bool(mine),
                       prev=(chosen - timedelta(days=1)).isoformat() if chosen > today else "",
                       next=(chosen + timedelta(days=1)).isoformat() if chosen < today + timedelta(days=MOVE_DAYS_AHEAD) else "")


@router.post("/panel/bookings/{item_id}/move")
def booking_move(request: Request, item_id: int, slot_id: int = Form(0), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        booking = _own_booking(s, request, item_id, b.id)
        slot = s.get(Slot, slot_id)
        mine = _staff_scope(s, request)
        if slot is None or slot.business_id != b.id or (mine and slot.staff_id != mine):
            raise HTTPException(status_code=404)  # a master moves only within her own times
        day, when = slot.start.date().isoformat(), fmt_slot(slot.start)
        now_local = _now_local(b)
        moved = reschedule(s, _rt(request), b, booking, slot, now_local, utcnow(), hidden_staff=samples.example_staff_ids(s, b))
        if moved.problem:
            s.rollback()
            _flash(request, moved.problem, "error")
            # a taken time: pick another on the same day; a booking that cannot move at all: back to the list
            return _back("/panel/bookings" if move_blocked(booking, now_local) else f"/panel/bookings/{item_id}/move?day={day}")
        s.commit()
        _flash(request, f"Запись перенесена на {when}. "
               + ("Клиенту написали в чат." if moved.told else "Сообщите клиенту сами: написать ему из Joop сейчас нельзя."))
    return _back("/panel/bookings")


@router.post("/panel/bookings/{item_id}/paid")
def booking_paid(request: Request, item_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        booking = _own_booking(s, request, item_id, b.id)
        told = deposits.mark_paid(s, _rt(request), b, booking, utcnow())
        s.commit()
        if told is None:
            _flash(request, "Эта запись уже не ждёт предоплаты: она отмечена раньше или снята по сроку. Проверьте список.", "error")
        else:
            _flash(request, "Предоплата отмечена." + (" Клиенту отправлено подтверждение." if told
                                                      else " Подтвердите клиенту сами: написать ему из системы сейчас нельзя."))
    return _back("/panel/bookings")


# --- orders ------------------------------------------------------------------------------------------------

ORDER_STATUSES = order_status.STATUSES


@router.get("/panel/orders")
def orders_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        orders = s.exec(select(Order).where(Order.business_id == b.id).order_by(Order.id.desc()).limit(100)).all()
        lines: dict[int, list[OrderLine]] = {}
        for line in s.exec(select(OrderLine).where(OrderLine.order_id.in_([o.id for o in orders] or [0])).order_by(OrderLine.id)).all():
            lines.setdefault(line.order_id, []).append(line)
        return _render(request, "orders.html", "orders", b, orders=orders, lines=lines, label=order_status.label,
                       sent_label=order_status.sent_label, next_steps=order_status.NEXT, channel_names=CHANNEL_NAMES)


@router.post("/panel/orders/{item_id}/status")
def order_move(request: Request, item_id: int, status: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        order = _own(s, Order, item_id, b.id)
        if status == order.status:
            pass
        elif not order_status.can_move(order, status):  # a stale tab: another person already moved this order
            _flash(request, f"Заказ #{order.id} уже «{order_status.label(order)}» — страница обновлена.", "error")
        else:
            sent, why = move_order(s, _rt(request), b, order, status, _who(request))
            if sent is not None:
                _flash(request, f"Заказ #{order.id}: {order_status.label(order)}. " + (
                    "Клиенту отправлено сообщение." if sent else
                    f"Написать клиенту не получилось: {why} Телефон клиента: {order.customer_phone}"), "ok" if sent else "error")
            s.commit()
    return _back("/panel/orders")


def move_order(s: Session, rt: Runtime, b: Business, order: Order, status: str, who: str) -> tuple[bool | None, str]:
    """Move an order to its next status (the caller checked order_status.can_move); the panel and the app share it.

    A cancelled order's goods go back on the shelf; the customer hears about the steps in order_status.NOTIFY.
    Returns order_status.notify's (sent, why): sent is None when the step is not told to the customer.
    The caller commits.
    """
    if status == "cancelled":
        stock.return_for_order(s, order.id, who, utcnow())  # the goods go back on the shelf
    order.status = status
    if status == "sent":
        order.sent_at = utcnow()
    s.add(order)
    return order_status.notify(s, rt, b, order, utcnow())  # «где мой заказ» answered before it is asked


# --- leads and conversations ---------------------------------------------------------------------------


@router.get("/panel/leads")
def leads_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        new = s.exec(select(Lead).where(Lead.business_id == b.id, Lead.status == "new").order_by(Lead.id.desc())).all()
        done = s.exec(
            select(Lead).where(Lead.business_id == b.id, Lead.status == "done").order_by(Lead.id.desc()).limit(50)
        ).all()
        from .deals import leads_with_deals

        # test chats' requests stay listed, marked «Тест», with no «В сделку» (made_in_test: a staff test on Telegram too)
        return _render(request, "leads.html", "leads", b, new=new, done=done, channel_names=CHANNEL_NAMES,
                       lead_deals=leads_with_deals(s, b, new + done), test_leads=made_in_test(s, b.id, new + done))


@router.post("/panel/leads/{item_id}/done")
def lead_done(request: Request, item_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        lead = _own(s, Lead, item_id, b.id)
        lead.status, lead.closed_by = "done", _who(request)
        s.add(lead)
        s.commit()
    return _back("/panel/leads")


@router.get("/panel/stock")
def stock_page(request: Request):
    """Goods with counts: the AI sells only what is there; a recount writes the difference down."""
    with new_session() as s:
        b = _business(s, request)
        items = s.exec(select(Service).where(Service.business_id == b.id).order_by(Service.sort, Service.id)).all()
        moves = s.exec(select(StockMove).where(StockMove.business_id == b.id).order_by(StockMove.id.desc()).limit(40)).all()
        names = {i.id: i.name for i in items}
        return _render(request, "stock.html", "stock", b, items=items, moves=moves, names=names, low={i.id for i in stock.low(s, b.id)})


@router.post("/panel/stock/{item_id}")
def stock_save(request: Request, item_id: int, counted: str = Form(""), minimum: str = Form("0"), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        item = _own(s, Service, item_id, b.id)
        value, low_mark = counted.strip().replace(" ", ""), minimum.strip()
        if (value and not (value.isascii() and value.isdigit())) or (low_mark and not (low_mark.isascii() and low_mark.isdigit())):
            _flash(request, "Остаток и минимум — целое число штук. Пустое поле — не отслеживать.", "error")
            return _back("/panel/stock")
        stock.recount(s, item, int(value) if value else None, int(low_mark) if low_mark else 0, _who(request), utcnow())
        s.commit()
    _flash(request, f"«{item.name}»: " + (f"на складе {item.stock} шт." if item.stock is not None else "остаток не отслеживается."))
    return _back("/panel/stock")


@router.get("/panel/cash")
def cash_page(request: Request, date: str = ""):
    """The day's cash and the month: payments recorded on visits, by method, master and service."""
    with new_session() as s:
        b = _business(s, request)
        now_local = _now_local(b)
        try:
            chosen = datetime.strptime(date, "%Y-%m-%d") if date else now_local
        except ValueError:
            chosen = now_local
        mine = _staff_scope(s, request)
        d = cash.day(s, b, chosen, now_local, staff_id=mine)
        m = cash.month(s, b, chosen, staff_id=mine)
        suggested = {x.id: cash.suggested(s, x) for x in d.unpaid}
        return _render(request, "cash.html", "cash", b, d=d, m=m, methods=cash.METHODS, suggested=suggested, chosen=chosen,
                       prev=(chosen - timedelta(days=1)).strftime("%Y-%m-%d"), next=(chosen + timedelta(days=1)).strftime("%Y-%m-%d"))


@router.post("/panel/bookings/{item_id}/pay")
def booking_pay(request: Request, item_id: int, amount: str = Form("0"), method: str = Form("cash"), receipt: str = Form(""),
                csrf: str = Form("")):
    """One tap after the visit: the amount is pre-filled from the price list, the method is a choice."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        row = _own_booking(s, request, item_id, b.id)
        try:
            value = int(str(amount).replace(" ", "") or 0)
        except ValueError:
            value = -1
        if row.status != "booked" or method not in cash.METHODS or not 0 <= value <= cash.MAX_PAYMENT:
            raise HTTPException(status_code=400)
        cash.record(row, value, method, utcnow(), receipt=receipt == "1")
        s.add(row)
        s.commit()
        when = row.start.strftime("%Y-%m-%d")
    return _back(f"/panel/cash?date={when}")


@router.post("/panel/bookings/{item_id}/receipt")
def booking_receipt(request: Request, item_id: int, csrf: str = Form("")):
    """The fiscal receipt for this payment was printed on the business's ККМ (Joop only keeps the mark)."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        row = _own_booking(s, request, item_id, b.id)
        if not row.paid_som:
            raise HTTPException(status_code=400)
        cash.mark_receipt(row, utcnow())
        s.add(row)
        s.commit()
        when = row.start.strftime("%Y-%m-%d")
    return _back(f"/panel/cash?date={when}")


@router.get("/panel/funnel")
def funnel_page(request: Request):
    """Requests of the last 30 days by stage; the AI moves them as it sees replies and the business's results, and a
    person can move one on, mark it «потерян» or bring it back when that happened outside the chat. The stages' words
    follow what the business does (funnel.words)."""
    with new_session() as s:
        b = _business(s, request)
        funnel.advance(s, b, utcnow())
        s.commit()
        f = funnel.report(s, b, utcnow())
        w = funnel.words(get_pack(b.niche))
        return _render(request, "funnel.html", "funnel", b, f=f, stages=funnel.STAGES, labels=w.labels(), w=w,
                       channel_names=CHANNEL_NAMES)


@router.post("/panel/funnel/{item_id}")
def funnel_move(request: Request, item_id: int, stage: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    if stage not in funnel.STAGES:
        raise HTTPException(status_code=400)
    with new_session() as s:
        b = _business(s, request)
        lead = s.get(Lead, item_id)
        if lead is None or lead.business_id != b.id:
            raise HTTPException(status_code=404)
        lead.stage = stage
        if stage in ("visited", "lost", "booked") and lead.status == "new":
            lead.status, lead.closed_by = "done", _who(request)
        s.add(lead)
        s.commit()
    return _back("/panel/funnel")


@router.get("/panel/customers")
def customers_page(request: Request, q: str = "", tag: str = ""):
    """Every customer, assembled by the AI from bookings, orders and dialogues: nobody types a card."""
    with new_session() as s:
        b = _business(s, request)
        rows = customers.listing(s, b, q, tag, staff_id=_staff_scope(s, request))
        tags = sorted({t for c in rows for t in c.tag_list})
        return _render(request, "customers.html", "customers", b, rows=rows[:300], total=len(rows), q=q, tag=tag, tags=tags,
                       channel_names=CHANNEL_NAMES)


@router.get("/panel/customers.csv")
def customers_csv(request: Request):
    with new_session() as s:
        b = _business(s, request)
        text = customers.export_csv(customers.listing(s, b, staff_id=_staff_scope(s, request)), b.timezone,
                                    customers.counted(get_pack(b.niche)))
    return PlainTextResponse(text, media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="customers.csv"'})


@router.get("/panel/customers/{key}")
def customer_card(request: Request, key: str):
    with new_session() as s:
        b = _business(s, request)
        card = customers.cards(s, b).get(key)
        mine = _staff_scope(s, request)
        if card is not None and mine:
            card = customers.for_staff(card, mine)  # her visits only
        if card is None:
            raise HTTPException(status_code=404)
        return _render(request, "customer.html", "customers", b, c=card, channel_names=CHANNEL_NAMES, master=bool(mine),
                       order_label=order_status.label)


@router.post("/panel/customers/{key}")
def customer_save(request: Request, key: str, note: str = Form(""), tags: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        card = customers.cards(s, b).get(key)
        mine = _staff_scope(s, request)
        if card is None or (mine and not any(x.staff_id == mine for x in card.bookings)):
            raise HTTPException(status_code=404)
        customers.save_note(s, b, key, note, tags)
        s.commit()
    _flash(request, "Заметка сохранена.")
    return _back(f"/panel/customers/{key}")


@router.get("/panel/conversations")
def conversations_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        convs = s.exec(
            select(Conversation).where(Conversation.business_id == b.id).order_by(Conversation.last_message_at.desc()).limit(100)
        ).all()
        last_ids = s.exec(
            select(func.max(Message.id)).where(Message.conversation_id.in_([c.id for c in convs] or [0])).group_by(Message.conversation_id)
        ).all()
        last = {m.conversation_id: m for m in s.exec(select(Message).where(Message.id.in_(list(last_ids) or [0]))).all()}
        return _render(
            request,
            "conversations.html",
            "conversations",
            b,
            rows=[(c, last.get(c.id)) for c in convs],
            now=utcnow(),
            channel_names=CHANNEL_NAMES,
        )


# What a printed QR code promises, by what this business's customers do in the chat (the counter card, the business
# cards and the sticker say the same thing: a dentist's card must not promise «заказ», a shop's not «запись»).
PROMISE = {"order": ("Заказ 24/7 — напишите нам", "и примем заказ", "Цены, наличие, заказ", "заказ"),
           "booking": ("Запись 24/7 — напишите нам", "и запишем на свободное время", "Цены, свободное время, запись", "запись"),
           "stay": ("Бронь 24/7 — напишите нам", "и забронируем даты", "Цены, свободные даты, бронь", "бронь"),
           "place": ("Бронь 24/7 — напишите нам", "и забронируем время", "Цены, свободное время, бронь", "бронь"),
           "request": ("Ответим 24/7 — напишите нам", "и примем заявку", "Цены, сроки, заявка", "заявка")}
PROMISE_KY = {"order": "Буйрутма 24/7 — бизге жазыңыз",  # check with a native speaker
              "booking": "Жазылуу 24/7 — бизге жазыңыз",
              "stay": "Брондоо 24/7 — бизге жазыңыз",  # check with a native speaker
              "place": "Брондоо 24/7 — бизге жазыңыз",  # check with a native speaker
              "request": "24/7 жооп беребиз — бизге жазыңыз"}  # check with a native speaker


# The settings field the AI reads as «how a customer gets served», named by what this business's customers do.
POLICY_LABEL = {"booking": "Порядок записи (например: администратор перезванивает и подтверждает время)",
                "order": "Порядок заказа (например: менеджер перезванивает и подтверждает заказ)",
                "stay": "Порядок брони (например: администратор перезванивает и подтверждает даты)",
                "place": "Порядок брони (например: администратор перезванивает и подтверждает время)",
                "request": "Порядок работы с заявкой (например: менеджер перезванивает и подтверждает дату и цену)"}


def promise_kind(niche: str) -> str:
    """Which PROMISE a business of this niche prints: order, booking, stay or request (the first outcome it has), and
    «place» where the booked time is a reserved room or lane (karaoke, bowling: Pack.books_places), a «бронь»."""
    pack = get_pack(niche)
    return "place" if pack.promise == "booking" and pack.books_places else pack.promise


def _print_target(request: Request, via: str) -> dict:
    """What a printed QR code points at (the counter card, the business cards): the link the owner picks among those
    where Joop actually answers (the chat on the site, the Telegram bot, WhatsApp) or the page where customers book
    themselves (joop/page_booking.py); else the first connected chat, with a note saying why the pick is not there."""
    from markupsafe import Markup

    from .. import page_booking

    from ..studio import phone_digits
    from .menu import qr_svg

    base = _base_url(request)
    with new_session() as s:
        b = _business(s, request)
        booking_why = page_booking.unavailable(s, b, utcnow())
    if b.telegram_bot_token and not b.telegram_bot_username:  # connected before the username was kept: ask Telegram once
        client = _rt(request).telegram(b)
        me = client.get_me() if client else None
        if me and me.get("username"):
            with new_session() as s:
                b = _business(s, request)
                b.telegram_bot_username = str(me["username"])
                s.add(b)
                s.commit()
    options = {"web": (f"{base}/c/{b.slug}", "Чат на сайте")}
    if b.telegram_bot_token and b.telegram_bot_username:  # only where Joop actually answers
        options["telegram"] = (f"https://t.me/{b.telegram_bot_username}", "Telegram")
    place = get_pack(b.niche).books_places  # a table or a room: the page says «Бронь онлайн»
    book_label = "Бронь онлайн" if place else "Запись онлайн"
    if booking_why == "":  # customers can book on the page right now
        options["book"] = (f"{base}/m/{b.slug}/book", book_label)
    whatsapp_on = bool(b.wa_phone_number_id and b.wa_access_token)
    phone = phone_digits(samples.customer_contact(b, "phone"))  # the link goes to customers: never the example's number
    if whatsapp_on and phone:
        options["whatsapp"] = (f"https://wa.me/{phone}", "WhatsApp")
    notes = {"telegram": "Telegram-бот ещё не подключён — подключите его в «Каналах», и ссылка появится.",
             "whatsapp": ("Укажите телефон для клиентов в «Настройках» — тот, что подключён к WhatsApp: на него поведёт ссылка."
                          if whatsapp_on else "WhatsApp ещё не подключён — подключите его в «Каналах», и ссылка появится."),
             "book": ("В вашей сфере клиенты не выбирают время на странице — код ведёт в чат." if booking_why == "niche"
                      else "Ваш график ведётся в Altegio: для записи без переписки используйте онлайн-запись Altegio. "
                           "Код ведёт в чат." if booking_why == "altegio"
                      else "Запись по ссылке сейчас не принимает записи: нужна подписка или пробный период." if booking_why == "unpaid"
                      else f"Запись по ссылке выключена — откройте страницу в разделе «{get_pack(b.niche).online_label}» "
                           "и включите там «Клиенты записываются сами», и код появится." if booking_why == "page"
                      else f"Запись по ссылке выключена — включите её в разделе «{get_pack(b.niche).online_label}» "
                           "(«Клиенты записываются сами») или в приложении, и код появится.")}
    note = "" if via in options or via not in notes else notes[via]
    chosen = via if via in options else ("telegram" if "telegram" in options else "whatsapp" if "whatsapp" in options else "web")
    url, label = options[chosen]
    kind = promise_kind(b.niche)
    return {"request": request, "b": b, "url": url, "label": label, "chosen": chosen, "qr": Markup(qr_svg(url)), "note": note,  # nosec B704 # segno escapes the address in the SVG
            "title": PROMISE[kind][0], "title_ky": PROMISE_KY[kind], "does": PROMISE[kind][1],
            "place": place,
            "choices": [("telegram", "Telegram"), ("whatsapp", "WhatsApp"), ("web", "Чат на сайте")]
                       + ([("book", book_label)] if booking_why not in ("niche", "altegio") else [])}


@router.get("/panel/card")
def counter_card(request: Request, via: str = ""):
    """A printable A5 card for the counter: a QR to the chat the owner picks, or to the page where customers book
    themselves, with Joop's name on it."""
    return templates.TemplateResponse(request, "counter_card.html", _print_target(request, via))


@router.get("/panel/cards")
def business_cards(request: Request, via: str = ""):
    """A printable A4 sheet of ten business cards (90 × 50 mm): the same QR as the counter card, the business's name
    and its contacts for customers — never the sign-up example's address or number (joop/samples.py)."""
    target = _print_target(request, via)
    b = target["b"]
    return templates.TemplateResponse(request, "business_cards.html", {
        **target, "phone": samples.customer_contact(b, "phone"), "address": samples.customer_contact(b, "address"),
        "instagram": b.ig_username.lstrip("@"),
    })


@router.get("/panel/gaps")
def gaps_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        now_local = _now_local(b)
        days = gaps.week(s, b, now_local)
        rows = gaps.candidates(s, b, now_local)
        return _render(request, "gaps.html", "gaps", b, days=days, rows=rows, free=sum(d.free for d in days), total=sum(d.total for d in days))


@router.post("/panel/gaps/{conv_id}/send")
def gaps_send(request: Request, conv_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        _own(s, Conversation, conv_id, b.id)
        cand = next((c for c in gaps.candidates(s, b, _now_local(b)) if c.conversation_id == conv_id), None)
        if cand is None:
            _flash(request, "Этого клиента уже не нужно приглашать: записался или получил приглашение.", "error")
            return _back("/panel/gaps")
        ok = gaps.send(s, _rt(request), b, cand, utcnow())
        s.commit()
    if ok:
        _flash(request, "Приглашение отправлено.")
    else:
        _flash(request, "Не удалось отправить: в этом канале сейчас нельзя написать первым — позвоните.", "error")
    return _back("/panel/gaps")


@router.post("/panel/gaps/send-all")
def gaps_send_all(request: Request, csrf: str = Form("")):
    _check_csrf(request, csrf)
    sent = 0
    with new_session() as s:
        b = _business(s, request)
        for cand in [c for c in gaps.candidates(s, b, _now_local(b)) if c.reachable]:
            sent += gaps.send(s, _rt(request), b, cand, utcnow())
        s.commit()
    _flash(request, f"Отправлено: {sent}.")
    return _back("/panel/gaps")


@router.get("/panel/conversations/{item_id}")
def conversation_page(request: Request, item_id: int, t: int = 0):
    with new_session() as s:
        b = _business(s, request)
        conv = _own(s, Conversation, item_id, b.id)
        if conv.reviewed_at is None and request.session.get("owner") is not True:  # the owner's first look, not the founder's
            conv.reviewed_at = utcnow()
            s.add(conv)
            s.commit()
            s.refresh(conv)
        messages = list(
            reversed(s.exec(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.desc()).limit(200)).all())
        )
        notes = s.exec(select(ConversationNote).where(ConversationNote.conversation_id == conv.id, ConversationNote.business_id == b.id)
                       .order_by(ConversationNote.id.desc()).limit(50)).all()
        since = messages[0].created_at if len(messages) == 200 else None  # notes older than the shown messages stay out
        feed = sorted([("msg", m.created_at, m) for m in messages] + [("note", n.created_at, n) for n in notes
                                                                         if since is None or n.created_at >= since],
                      key=lambda x: x[1])
        return _render(
            request,
            "conversation.html",
            "conversations",
            b,
            conv=conv,
            messages=messages,
            feed=feed,
            paused=bool(conv.ai_paused_until and conv.ai_paused_until > utcnow()),
            channel_names=CHANNEL_NAMES,
            reply_blocked=staff_reply.blocked(conv, utcnow()),
            replies=quick_replies.listing(s, b),
            draft=next((quick_replies.fill(r.text, b, conv) for r in quick_replies.listing(s, b) if r.id == t), ""),
        )


@router.post("/panel/conversations/{item_id}/reply")
def conversation_reply(request: Request, item_id: int, text: str = Form(""), csrf: str = Form("")):
    """Staff answer the customer from the panel, through the customer's channel (joop/staff_reply.py)."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        conv = _own(s, Conversation, item_id, b.id)
        sent, problem = staff_reply.send(s, _rt(request), b, conv, text, utcnow(), author=_who(request))
        s.commit()
    if sent:
        _flash(request, f"Ответ отправлен. ИИ не вмешивается в этот диалог {takeover_words(b.takeover_minutes)}; заявки из него отмечены выполненными.")
    else:
        _flash(request, problem, "error")
    return _back(f"/panel/conversations/{item_id}")


MAX_NOTE = 1000


@router.post("/panel/conversations/{item_id}/block")
def conversation_block(request: Request, item_id: int, action: str = Form("block"), csrf: str = Form("")):
    """The block list: Joop does not answer, store, note, mail or invite this chat until staff take it off."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        conv = _own(s, Conversation, item_id, b.id)
        if conv.channel == TEST_CHANNEL or (conv.channel == "web" and action != "unblock"):
            raise HTTPException(status_code=400)  # a web visitor gets a new id by clearing the browser: a block would not hold
        if action == "unblock":
            conv.blocked_at, conv.blocked_by = None, ""
            _flash(request, "Чат снят с чёрного списка: ИИ снова отвечает.")
        else:
            conv.blocked_at, conv.blocked_by = utcnow(), _who(request)
            _flash(request, "Чат в чёрном списке: новые сообщения не сохраняются, ИИ молчит, рассылки и приглашения в свободные окна сюда не идут.")
        s.add(conv)
        s.commit()
    return _back(f"/panel/conversations/{item_id}")


@router.post("/panel/conversations/{item_id}/real")
def conversation_real(request: Request, item_id: int, csrf: str = Form("")):
    """Staff say a chat marked as a test (joop/stats.py) is a real customer: it counts again, past numbers included."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        conv = _own(s, Conversation, item_id, b.id)
        if conv.staff_test:
            conv.staff_test = False
            s.add(conv)
            s.commit()
            _flash(request, "Чат снова считается клиентом: он входит в цифры, отчёты и CRM.")
    return _back(f"/panel/conversations/{item_id}")


@router.post("/panel/conversations/{item_id}/note")
def conversation_note(request: Request, item_id: int, text: str = Form(""), csrf: str = Form("")):
    """A staff-only note in the dialogue: the customer and the AI never see it."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        conv = _own(s, Conversation, item_id, b.id)
        text = text.strip()[:MAX_NOTE]
        if not text:
            _flash(request, "Заметка пустая.", "error")
            return _back(f"/panel/conversations/{item_id}#notes")
        s.add(ConversationNote(business_id=b.id, conversation_id=conv.id, author=_who(request), text=text, created_at=utcnow()))
        s.commit()
    return _back(f"/panel/conversations/{item_id}#notes")


@router.post("/panel/conversations/{item_id}/note/{note_id}/delete")
def conversation_note_delete(request: Request, item_id: int, note_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        note = _own(s, ConversationNote, note_id, b.id)
        if note.conversation_id != item_id:
            raise HTTPException(status_code=404)
        s.delete(note)
        s.commit()
    return _back(f"/panel/conversations/{item_id}#notes")


@router.post("/panel/conversations/{item_id}/pause")
def conversation_pause(request: Request, item_id: int, hours: int = Form(24), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        conv = _own(s, Conversation, item_id, b.id)
        conv.ai_paused_until = utcnow() + timedelta(hours=max(1, min(hours, 24 * 30)))
        s.add(conv)
        s.commit()
        _flash(request, "ИИ не будет отвечать в этом диалоге. Отвечайте клиенту сами.")
    return _back(f"/panel/conversations/{item_id}")


@router.post("/panel/conversations/{item_id}/resume")
def conversation_resume(request: Request, item_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        conv = _own(s, Conversation, item_id, b.id)
        conv.ai_paused_until = None
        s.add(conv)
        s.commit()
        _flash(request, "ИИ снова отвечает в этом диалоге.")
    return _back(f"/panel/conversations/{item_id}")


# --- settings and channels -------------------------------------------------------------------------------


@router.get("/panel/settings")
def settings_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        return _render(
            request,
            "settings.html",
            "settings",
            b,
            weekdays=list(enumerate(WEEKDAYS_SHORT, start=1)),
            days_off=parse_days_off(b.days_off),
            closed_dates=show_closed_dates(b.closed_dates, local_now(b.timezone).date()),
            timezones=TIMEZONES,
            packs=picker_packs(keep=b.niche),
            admins=admin_chat_ids(b),
            alerts_off=bool(admin_chat_ids(b)) and not b.telegram_bot_token,
            alerts_other_bot=alerts_other_bot(b),
            admin_link=admin_link(b),
            example_settings=samples.example_settings(b),  # still the sign-up example's: not for real customers
            example_contacts=samples.example_contact_words(b),
            example_terms=samples.example_terms(b),
            policy_label=POLICY_LABEL[promise_kind(b.niche)],
            # what «пусто — стандартное» sends: the sphere's own question (engine.default_greeting), not a clinic's
            greeting_default=default_greeting(get_pack(b.niche)).format(name=b.name),
        )


def _save_closed_dates(s: Session, request: Request, b: Business, typed: str) -> bool:
    """Holidays and a vacation: no times offered on them, and the owner hears about bookings already there.
    False when what was typed could not be read (flashed) and nothing changed."""
    today = local_now(b.timezone).date()
    days, problem = read_closed_dates(typed, today)
    if problem:
        _flash(request, f"Нерабочие дни не сохранены. {problem}", "error")
        return False
    b.closed_dates = ",".join(d.isoformat() for d in days)
    booked = close_dates(s, b, {d for d in days if d >= today})
    if booked:
        _flash(request, f"На нерабочие дни уже есть {booked} {plural(booked, 'запись', 'записи', 'записей')} — перенесите или "
                        "отмените их в «Записях» и предупредите клиентов.", "error")
    return True


@router.post("/panel/settings/close-holiday")
async def close_holiday(request: Request):
    form = await request.form()
    return await run_in_threadpool(_close_holiday, request, form)


def _close_holiday(request: Request, form):
    """The dashboard's one click: close the coming public holidays (joop/holidays.py) as «Нерабочие дни»."""
    _check_csrf(request, str(form.get("csrf", "")))
    with new_session() as s:
        b = _business(s, request)
        today = local_now(b.timezone).date()
        found = holidays.upcoming(today, b.closed_dates, b.days_off)
        if found is None or form.get("first") != found.first.isoformat():
            _flash(request, "Этих праздников уже нет в подсказке.", "error")
            return _back("/panel")
        kept = show_closed_dates(b.closed_dates, today)
        if not _save_closed_dates(s, request, b, f"{kept}, {found.typed}" if kept else found.typed):
            return _back("/panel")
        s.add(b)
        s.commit()
        _flash(request, f"Закрыто: {found.name}, {found.typed}. Изменить можно в настройках.")
    return _back("/panel")


@router.post("/panel/settings")
async def settings_save(request: Request):
    form = await request.form()
    return await run_in_threadpool(_settings_save, request, form)


def _settings_save(request: Request, form):
    """In a worker thread: it writes to the database, and a write waits while another holds SQLite's lock. On the event
    loop that wait froze every request (tests/test_event_loop.py)."""
    _check_csrf(request, str(form.get("csrf", "")))

    def text(key: str, limit: int = 300) -> str:
        return str(form.get(key, "")).strip()[:limit]

    def hour(key: str, default: int) -> int:
        try:
            return max(0, min(23, int(str(form.get(key, default)))))
        except ValueError:
            return default

    with new_session() as s:
        b = _business(s, request)
        if text("name"):
            b.name = text("name", 120)
        b.address, b.phone, b.hours_text = text("address"), text("phone", 60), text("hours_text")
        start, end = parse_hhmm(text("work_start")), parse_hhmm(text("work_end"))
        if start and end and end > start:
            b.work_start, b.work_end = f"{start:%H:%M}", f"{end:%H:%M}"
        else:
            _flash(request, "Часы работы не сохранены: конец должен быть позже начала.", "error")
        b.days_off = ",".join(str(d) for d in range(1, 8) if form.get(f"off{d}"))
        if "closed_dates" in form:
            _save_closed_dates(s, request, b, text("closed_dates", 500))
        if text("timezone") in TIMEZONES:
            b.timezone = text("timezone")
        if text("niche") in all_packs():
            b.niche = text("niche")
        b.extra_rules = text("extra_rules", 3000)
        b.description = text("description", 1000)
        b.tone = text("tone", 300)
        b.booking_policy = text("booking_policy", 1000)
        b.greeting = text("greeting", 1000)
        b.bot_enabled = bool(form.get("bot_enabled"))
        for key in ("min_order", "delivery_fee", "free_delivery_from"):
            try:
                setattr(b, key, max(0, int(str(form.get(key) or 0).replace(" ", ""))))
            except ValueError:
                pass
        try:
            minutes = int(str(form.get("takeover_minutes") or b.takeover_minutes))
            b.takeover_minutes = minutes if minutes in TAKEOVER_CHOICES else b.takeover_minutes
        except ValueError:
            pass
        if "self_service_shown" in form:  # the box is shown only to businesses that book times
            b.self_service = bool(form.get("self_service"))
        b.reminder_hour = hour("reminder_hour", b.reminder_hour)
        b.digest_hour = hour("digest_hour", b.digest_hour)
        if "lead_nudge_minutes" in form:
            try:
                b.lead_nudge_minutes = max(0, min(int(str(form.get("lead_nudge_minutes") or 0)), 480))
            except ValueError:
                pass
        if "deposit_amount" in form:  # the card is shown only to businesses that book times
            try:
                amount = max(0, min(int(str(form.get("deposit_amount") or 0).replace(" ", "")), 100_000))
                b.deposit_hours = max(1, min(int(str(form.get("deposit_hours") or 2)), 48))
            except ValueError:
                amount = b.deposit_amount
            b.deposit_details = text("deposit_details")
            b.deposit_auto_cancel = bool(form.get("deposit_auto_cancel"))
            if amount and not b.deposit_details:
                amount = 0
                _flash(request, "Предоплата не включена: напишите, как оплатить.", "error")
            b.deposit_amount = amount
        if "nudge_unfinished" in form or "release_unconfirmed_hours" in form:
            b.nudge_unfinished = bool(form.get("nudge_unfinished"))
        if "release_unconfirmed_hours" in form:
            try:
                b.release_unconfirmed_hours = max(0, min(int(str(form.get("release_unconfirmed_hours") or 0)), confirm.MAX_RELEASE_HOURS))
            except ValueError:
                pass
        s.add(b)
        s.commit()
    _flash(request, "Настройки сохранены.")
    return _back("/panel/settings")


@router.post("/panel/settings/link-code")
def settings_new_code(request: Request, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        b.admin_link_code = new_link_code()
        s.add(b)
        s.commit()
    _flash(request, "Новый код создан. Старый больше не работает.")
    return _back("/panel/settings")


@router.post("/panel/settings/unlink")
def settings_unlink(request: Request, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        b.admin_chat_ids = ""
        b.admin_link_code = new_link_code()
        s.add(b)
        s.commit()
    _flash(request, "Все чаты отвязаны от уведомлений.")
    return _back("/panel/settings")


@router.post("/panel/settings/password")
def settings_password(request: Request, current: str = Form(""), new: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        if not verify_password(current, b.admin_password_hash):
            _flash(request, "Текущий пароль неверный.", "error")
        elif len(new) < 8:
            _flash(request, "Новый пароль должен быть не короче 8 символов.", "error")
        else:
            b.admin_password_hash = hash_password(new)
            s.add(b)
            s.commit()
            request.session["opw"] = owner_mark(b)  # this session stays; every other one ends
            # the app's too: every token carries this password's mark (mobile.py: _fingerprint), the staff's as well
            _flash(request, "Пароль изменён. Все другие входы закрыты — и в панели, и в приложении.")
    return _back("/panel/settings")


@router.get("/panel/channels")
def channels_page(request: Request):
    settings = _settings(request)
    with new_session() as s:
        b = _business(s, request)
        if b.telegram_bot_token and not b.test_link_code:  # the secret of the «Написать боту» link, made once
            b.test_link_code = new_test_code()
            s.add(b)
            s.commit()
            s.refresh(b)
        base = settings.public_base_url
        return _render(
            request,
            "channels.html",
            "channels",
            b,
            public_base=base,
            polled=b.id in _rt(request).polled,
            telegram_url=f"{base}/webhooks/telegram/{b.slug}" if base else "",
            meta_url=f"{base}/webhooks/meta" if base else "",
            meta_ready=bool(settings.meta_verify_token and (settings.meta_app_secret or settings.instagram_app_secret)),
            ig_login_ready=ig_login.ready(settings),
            altegio_shared=bool(settings.altegio_partner_token),
            business_os_ready=bool(settings.business_os_url),
            chat_url=f"{base or str(request.base_url).rstrip('/')}/c/{b.slug}",
            chat_qr=_chat_qr(f"{base or str(request.base_url).rstrip('/')}/c/{b.slug}"),
            altegio_synced=utc_to_local(b.altegio_synced_at, b.timezone) if b.altegio_synced_at else None,
            ig_keywords=ig_comments.default_keywords(b.niche),  # what an empty field means for this sphere
        )


@router.get("/panel/sticker", response_class=HTMLResponse)
def sticker_page(request: Request):
    """A printable A4 sheet of four stickers: "ask a question, we answer at once" with the chat's QR code."""
    from .menu import qr_svg

    settings = _settings(request)
    with new_session() as s:
        b = _business(s, request)
        url = f"{settings.public_base_url or str(request.base_url).rstrip('/')}/c/{b.slug}"
        topics = PROMISE[promise_kind(b.niche)][2]  # what the sticker promises is what this business does
        return templates.TemplateResponse(request, "sticker.html", {"request": request, "business": b, "qr": qr_svg(url, scale=6),
                                                                    "topics": topics})


def _chat_qr(url: str) -> str:
    from .menu import qr_svg

    return qr_svg(url, scale=4, sized=True)


@router.post("/panel/altegio")
def altegio_save(request: Request, location_id: str = Form(""), token: str = Form(""), clear_token: str = Form(""),
                 action: str = Form("connect"), csrf: str = Form("")):
    """Connect the salon's Altegio location: check the ID by loading its services and team right away;
    the free times follow within a minute (scheduler)."""
    from .. import altegio

    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        if action == "disconnect":
            b.altegio_location_id, b.altegio_error, b.altegio_synced_at = 0, "", None
            s.add(b)
            s.commit()
            _flash(request, "Altegio отключён. Прайс и сотрудники остались; включите нужных вручную в разделе «Сотрудники».")
            return _back("/panel/channels")
        if not get_pack(b.niche).has("booking"):  # no times to book in this niche: Altegio would add nothing
            _flash(request, "Altegio — для записи на время, а в вашей сфере клиенты не записываются на время.", "error")
            return _back("/panel/channels")
        digits = "".join(ch for ch in location_id if ch.isdigit())[:12]
        if not digits or int(digits) <= 0:
            _flash(request, "Укажите ID филиала в Altegio — это число из адреса вашей онлайн-записи.", "error")
            return _back("/panel/channels")
        b.altegio_location_id = int(digits)
        if clear_token:
            b.altegio_token = ""
        elif token.strip():
            b.altegio_token = token.strip()[:500]
        client = _rt(request).altegio(b)
        if client is None:
            _flash(request, "Нет ключа Altegio: вставьте ключ партнёра или попросите нас включить общий ключ.", "error")
            s.add(b)
            s.commit()
            return _back("/panel/channels")
        try:
            res = altegio.sync(s, b, client, utcnow(), with_slots=False)
        except altegio.AltegioError as exc:
            s.rollback()
            _flash(request, f"Altegio не принял подключение ({exc.status or 'нет связи'}). Проверьте ID филиала и ключ.", "error")
            return _back("/panel/channels")
        b.altegio_synced_at = None  # the scheduler loads the free times on its next round
        s.add(b)
        s.commit()
        _flash(request, f"Altegio подключён: услуг {res.services}, сотрудников {res.staff}. Свободные окна загрузятся в течение минуты.")
    return _back("/panel/channels")


@router.post("/panel/crm")
def crm_save(request: Request, domain: str = Form(""), token: str = Form(""), pipeline_id: str = Form(""),
             action: str = Form("connect"), csrf: str = Form("")):
    """Connect amoCRM / Kommo: check the token on the account right away; deals follow with the scheduler."""
    from .. import crm

    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        if action == "disconnect":
            b.crm_domain, b.crm_token, b.crm_error = "", "", ""
            s.add(b)
            s.commit()
            _flash(request, "amoCRM отключён: новые записи и заявки туда больше не уходят.")
            return _back("/panel/channels")
        base = crm.base_url(domain)
        if not base:
            _flash(request, "Укажите адрес аккаунта amoCRM, например mycompany.amocrm.ru или mycompany.kommo.com.", "error")
            return _back("/panel/channels")
        key = token.strip()[:2000] or b.crm_token
        if not key:
            _flash(request, "Вставьте долгосрочный токен из настроек интеграции amoCRM.", "error")
            return _back("/panel/channels")
        try:
            account = crm.AmoClient(_rt(request).http, base, key).account()
        except crm.CrmError as exc:
            _flash(request, f"amoCRM не принял подключение ({exc.status or 'нет связи'}). Проверьте адрес и токен.", "error")
            return _back("/panel/channels")
        digits = "".join(ch for ch in pipeline_id if ch.isdigit())[:12]
        b.crm_domain, b.crm_token, b.crm_pipeline_id, b.crm_error = base.removeprefix("https://"), key, int(digits or 0), ""
        s.add(b)
        s.commit()
        name = str(account.get("name") or "").strip()
        _flash(request, f"amoCRM подключён{(': ' + name) if name else ''}. Новые записи, заявки и заказы будут появляться там как сделки в течение нескольких минут.")
    return _back("/panel/channels")


@router.post("/panel/business-os")
def business_os_save(request: Request, key: str = Form(""), action: str = Form("connect"), csrf: str = Form("")):
    """Connect Business OS: check the key with this server's Business OS right away; deals follow with the scheduler."""
    from .. import business_os

    _check_csrf(request, csrf)
    settings = _settings(request)
    with new_session() as s:
        b = _business(s, request)
        if action == "disconnect":
            b.bos_key, b.bos_company, b.bos_error = "", "", ""
            s.add(b)
            s.commit()
            _flash(request, "Business OS отключён: новые записи и заявки туда больше не уходят.")
            return _back("/panel/channels")
        if not settings.business_os_url:
            _flash(request, "Business OS пока не подключён к Joop AI на этом сервере.", "error")
            return _back("/panel/channels")
        value = key.strip()[:200] or b.bos_key
        if not value:
            _flash(request, "Вставьте ключ из Business OS: «Настройки → Интеграции → Создать ключ».", "error")
            return _back("/panel/channels")
        try:
            info = business_os.BosClient(_rt(request).http, settings.business_os_url, value).connection()
        except business_os.BosError as exc:
            _flash(request, f"Business OS не принял ключ ({exc.status or 'нет связи'}). Проверьте, что ключ скопирован целиком.", "error")
            return _back("/panel/channels")
        b.bos_key, b.bos_company, b.bos_error = value, str(info.get("organization") or "").strip()[:200], ""
        s.add(b)
        s.commit()
        name = b.bos_company
        _flash(request, f"Business OS подключён{(': ' + name) if name else ''}. Новые записи, заявки и заказы будут появляться там как сделки в течение нескольких минут.")
    return _back("/panel/channels")


@router.post("/panel/channels")
async def channels_save(request: Request):
    form = await request.form()
    return await run_in_threadpool(_channels_save, request, form)


def _channels_save(request: Request, form):
    """In a worker thread: it waits on Instagram (the account's username). On the event loop that froze every request
    (tests/test_event_loop.py)."""
    _check_csrf(request, str(form.get("csrf", "")))

    def value(key: str) -> str:
        return str(form.get(key, "")).strip()

    with new_session() as s:
        b = _business(s, request)
        # The bot token is not saved here: /panel/setup/telegram checks it with Telegram first and sets the webhook.
        for field in ("wa_access_token", "ig_access_token"):
            if form.get(f"clear_{field}"):
                setattr(b, field, "")
            elif value(field):
                setattr(b, field, value(field))
                if field == "ig_access_token":
                    b.ig_token_refreshed_at = utcnow()  # a freshly pasted token is valid for 60 days
        kept = []  # an account id alone proves nothing: whoever typed someone else's id first got their messages
        for field, token in (("wa_phone_number_id", "wa_access_token"), ("ig_account_id", "ig_access_token")):
            new_id = value(field)[:120]
            if new_id and new_id != getattr(b, field) and not value(token):
                kept.append(field)
        for field in ("wa_phone_number_id", "wa_reminder_template", "wa_missed_call_template", "ig_account_id"):
            if field not in kept:
                setattr(b, field, value(field)[:120])
        if kept:
            _flash(request, "Новый ID аккаунта сохраняется только вместе с его токеном доступа, он не сохранён. "
                            "Для Instagram проще нажать «Подключить Instagram».", "error")
        b.ig_comments = bool(form.get("ig_comments"))
        b.ig_comment_keywords = value("ig_comment_keywords")[:300]
        b.ig_comment_public_reply = value("ig_comment_public_reply")[:200]
        b.wa_template_lang = value("wa_template_lang") or "ru"
        with s.no_autoflush:  # nothing is written before Instagram answers: a write would hold SQLite's lock meanwhile
            for field, column in (("wa_phone_number_id", Business.wa_phone_number_id), ("ig_account_id", Business.ig_account_id)):
                account = getattr(b, field)
                if account and s.exec(select(Business).where(column == account, Business.id != b.id)).first():
                    _flash(request, "Этот аккаунт уже подключён к другой компании.", "error")
                    return _back("/panel/channels")
            if not (b.ig_account_id and b.ig_access_token):
                b.ig_username = ""
            elif value("ig_access_token") or not b.ig_username:  # a new token, or connected before the username was kept
                client = _rt(request).instagram(b)
                b.ig_username = str((client.get_me() if client else {}).get("username") or "")
        s.add(b)
        s.commit()
    _flash(request, "WhatsApp и Instagram сохранены.")
    return _back("/panel/channels")


@router.post("/panel/channels/instagram")
def instagram_login_start(request: Request, csrf: str = Form("")):
    """«Подключить Instagram»: off to Instagram's login, with a one-time `state` that the callback must bring back."""
    _check_csrf(request, csrf)
    settings = _settings(request)
    with new_session() as s:
        _business(s, request)  # logged in as the owner (OWNER_ONLY)
    if not ig_login.ready(settings):
        _flash(request, "Подключение Instagram одной кнопкой ещё не настроено на сервере.", "error")
        return _back("/panel/channels")
    state = secrets.token_urlsafe(24)
    request.session["ig_state"] = state
    return RedirectResponse(ig_login.authorize_url(settings, state), status_code=303)


@router.get(ig_login.CALLBACK_PATH)
def instagram_login_done(request: Request, code: str = "", state: str = "", error: str = "", error_reason: str = ""):
    """Instagram sends the owner back here: allowed (`code`) or cancelled (`error`)."""
    with new_session() as s:
        _business(s, request)  # still logged in as the owner, before anything else
    expected = request.session.pop("ig_state", "")
    if not state or not expected or not same_secret(state, expected):
        _flash(request, "Ссылка устарела. Нажмите «Подключить Instagram» ещё раз.", "error")
        return _back("/panel/channels")
    if error or not code:
        _flash(request, "Подключение Instagram отменено." if error_reason == "user_denied" or error == "access_denied"
               else "Instagram не дал доступ. Нажмите «Подключить Instagram» ещё раз.", "error")
        return _back("/panel/channels")
    settings = _settings(request)
    try:
        account = ig_login.connect(_rt(request).http, settings, code)
    except ig_login.LoginFailed as exc:
        _flash(request, str(exc), "error")
        return _back("/panel/channels")
    with new_session() as s:
        b = _business(s, request)
        # Instagram's own login proves this owner controls the account now: a company that only typed its id loses it.
        for other in s.exec(select(Business).where(Business.ig_account_id == account.account_id, Business.id != b.id)).all():
            other.ig_account_id, other.ig_access_token, other.ig_username = "", "", ""
            s.add(other)
        b.ig_account_id, b.ig_access_token, b.ig_username = account.account_id, account.token, account.username
        b.ig_token_refreshed_at = utcnow()  # 60 days from now; the scheduler refreshes it weekly
        s.add(b)
        s.commit()
    who = f" @{account.username}" if account.username else ""
    _flash(request, f"Instagram{who} подключён. Напишите в Директ этого аккаунта с другого профиля — ИИ ответит.")
    return _back("/panel/channels")


@router.post("/panel/channels/missed-calls")
def missed_calls_switch(request: Request, csrf: str = Form(""), action: str = Form("")):
    """Turn the missed-call address on (a new secret each time, so an old phone setup stops working) or off."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        b.missed_call_token = new_secret() if action == "on" else ""
        s.add(b)
        s.commit()
    _flash(request, "Пропущенные звонки включены: настройте телефон по шагам ниже." if action == "on"
           else "Пропущенные звонки отключены.")
    return _back("/panel/channels#missed-calls")


@router.post("/panel/channels/telegram/disconnect")
def telegram_disconnect(request: Request, csrf: str = Form("")):
    """Stop the bot: Telegram stops sending its messages here (best effort), then the token is removed."""
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _business(s, request)
        client = _rt(request).telegram(b)
        if client is not None:
            try:
                client.delete_webhook()
            except Exception:  # noqa: BLE001 - Telegram unreachable: the token is removed anyway
                log.warning("Telegram webhook not deleted for %s", b.slug)
        if b.admin_chat_ids and not b.admin_bot and b.telegram_bot_token:
            b.admin_bot = bot_id(b.telegram_bot_token)  # linked before 0063: a different bot later must not inherit them
        b.telegram_bot_token = ""
        b.telegram_bot_username = ""  # the counter card must not point at a bot that no longer answers
        s.add(b)
        s.commit()
        alerts = bool(admin_chat_ids(b))  # they went through this bot: the chats stay linked for a reconnect
    _flash(request, "Бот отключён: в Telegram ИИ больше не отвечает" + (", и уведомления о записях и заявках больше не приходят"
                    if alerts else "") + ". Подключить снова — вставьте токен.")
    return _back("/panel/channels#telegram")


@router.post("/panel/channels/telegram/webhook")
def telegram_connect(request: Request, csrf: str = Form("")):
    _check_csrf(request, csrf)
    settings = _settings(request)
    with new_session() as s:
        b = _business(s, request)
    client = _rt(request).telegram(b)
    if client is None:
        _flash(request, "Сначала сохраните токен бота.", "error")
        return _back("/panel/channels")
    if b.id in _rt(request).polled:  # python -m joop dev, demo.command: a webhook would stop the polling the bot answers by
        _flash(request, "Этот компьютер сам забирает сообщения бота у Telegram: вебхук не нужен, бот уже отвечает.")
        return _back("/panel/channels")
    if not settings.public_base_url.startswith("https://"):
        _flash(request, "Нужен PUBLIC_BASE_URL с https. Для теста на компьютере используйте режим опроса: python -m joop dev.", "error")
        return _back("/panel/channels")
    me = client.get_me()
    if not me:
        _flash(request, "Telegram не принял токен. Проверьте его у @BotFather.", "error")
        return _back("/panel/channels")
    with new_session() as s:
        b = _business(s, request)
        b.telegram_bot_username = str(me.get("username") or "")
        s.add(b)
        s.commit()
    if client.set_webhook(f"{settings.public_base_url}/webhooks/telegram/{b.slug}", b.telegram_secret):
        _flash(request, f"Бот @{me.get('username', '')} подключён. Напишите ему, чтобы проверить.")
    else:
        _flash(request, "Не удалось подключить вебхук. Проверьте, что адрес сервера доступен из интернета.", "error")
    return _back("/panel/channels")


# --- webhooks ------------------------------------------------------------------------------------------


@router.post("/webhooks/telegram/{slug}")
async def telegram_webhook(slug: str, request: Request, background: BackgroundTasks):
    secret = request.headers.get("x-telegram-bot-api-secret-token", "")
    with new_session() as s:
        business = s.exec(select(Business).where(Business.slug == slug)).first()
    if business is None or not business.telegram_secret or not same_secret(secret, business.telegram_secret):
        raise HTTPException(status_code=403)
    try:
        update = await request.json()
    except ValueError:
        raise HTTPException(status_code=400) from None
    if isinstance(update, dict) and "business_connection" in update:  # the owner added the bot to their own Telegram
        background.add_task(workers.run, tgbusiness.handle_update, _rt(request), business.id, update)
        return {"ok": True}
    incoming = parse_update(update) if isinstance(update, dict) else None
    if incoming is not None:
        background.add_task(workers.run, process_incoming, _rt(request), business.id, incoming)
    return {"ok": True}


@router.post("/webhooks/missed-call/{slug}")
async def missed_call_webhook(slug: str, request: Request, background: BackgroundTasks):
    """A missed call from the owner's phone (an Android automation app) or a PBX: joop/missed_calls.py.

    The secret goes in the X-Joop-Token header, not in the address, so it never lands in access logs; the number
    goes in the body (form or JSON), or in the address for a PBX that can send nothing else."""
    token = request.headers.get("x-joop-token", "")
    with new_session() as s:
        business = s.exec(select(Business).where(Business.slug == slug)).first()
    if business is None or not business.missed_call_token or not same_secret(token, business.missed_call_token):
        raise HTTPException(status_code=403)
    params: dict = dict(request.query_params)
    if "json" in request.headers.get("content-type", ""):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            params.update(body)
    else:
        params.update(dict(await request.form()))
    phone = missed_calls.caller(params)
    if phone:
        background.add_task(workers.run, missed_calls.process, _rt(request), business.id, phone)
    else:  # hidden or unreadable number: the call is still not lost
        background.add_task(workers.run, notify_admins, _rt(request), business, [missed_calls.unknown_note(missed_calls.raw_caller(params))])
    return {"ok": True, "phone": bool(phone)}


@router.get("/webhooks/meta")
def meta_verify(request: Request):
    params = request.query_params
    token = _settings(request).meta_verify_token
    if params.get("hub.mode") == "subscribe" and token and same_secret(params.get("hub.verify_token", ""), token):
        return PlainTextResponse(params.get("hub.challenge", ""))
    raise HTTPException(status_code=403)


@router.post("/webhooks/meta")
async def meta_events(request: Request, background: BackgroundTasks):
    settings = _settings(request)
    app_secrets = [x for x in (settings.meta_app_secret, settings.instagram_app_secret) if x]
    if not app_secrets:
        raise HTTPException(status_code=503, detail="META_APP_SECRET is not configured")
    raw = await request.body()
    if not verify_signature(app_secrets, raw, request.headers.get("x-hub-signature-256", "")):
        raise HTTPException(status_code=403)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400) from None
    events = parse_meta_payload(payload) if isinstance(payload, dict) else []
    chats: dict[tuple[int, str, str], list[IncomingMessage]] = {}  # one POST carries messages of several chats and businesses
    if events:
        with new_session() as s:
            for channel, account_id, incoming in events:
                column = Business.wa_phone_number_id if channel == "whatsapp" else Business.ig_account_id
                business = s.exec(select(Business).where(column == account_id)).first() if account_id else None
                if business is None:
                    log.warning("No business is connected to %s account %s", channel, account_id)
                    continue
                if incoming.reply_to and (ig_comments.own(business, incoming.text, incoming.user_name)
                                          or not ig_comments.wanted(business, incoming.text)):
                    continue  # the business's own comment (the pointer Joop posted), one that asks nothing («Красиво!»), or the feature is off
                if incoming.reply_to:  # one Direct opening per commenter a day: 300 «?» comments must not become 300 public replies
                    key, day = f"igc:{business.id}:{incoming.chat_id}", local_now(business.timezone).strftime("%Y-%m-%d")
                    if daily_count(key, day) >= 1:
                        continue
                    daily_bump(key, day)
                chats.setdefault((business.id, incoming.channel, incoming.chat_id), []).append(incoming)
    if chats:
        background.add_task(_answer_side_by_side, _rt(request), chats)
    return PlainTextResponse("EVENT_RECEIVED")


async def _answer_side_by_side(rt: Runtime, chats: dict[tuple[int, str, str], list[IncomingMessage]]) -> None:
    """The chats of one POST each in a thread of its own; a chat's messages in their order (dispatch.process_chat).

    A request's background tasks run one after another. As one task a message, a customer waited for every chat ahead
    of theirs in the POST: for its whole queue when that chat was being flooded."""
    async with anyio.create_task_group() as group:
        for (business_id, _, _), messages in chats.items():
            group.start_soon(workers.run, _answer_chat, rt, business_id, messages)


def _answer_chat(rt: Runtime, business_id: int, messages: list[IncomingMessage]) -> None:
    try:
        process_chat(rt, business_id, messages)
    except Exception:  # an error here would cancel the other chats of the POST
        log.exception("Failed to process %d message(s) of business %s", len(messages), business_id)


# --- app factory ----------------------------------------------------------------------------------------


def _demo_companies(settings: Settings, rt: Runtime) -> None:
    """A demo server that starts on an empty database makes its example companies (DEMO_COMPANIES), and its Telegram
    bot (DEMO_TELEGRAM_TOKEN) is connected to one of them. A failure here must not keep the server from starting: it
    is then a demo without examples or without the bot, and the log says why."""
    if not (settings.demo_companies or settings.demo_telegram_token):
        return
    from .. import demo_companies

    try:
        with new_session() as s:
            demo_companies.seed(s, settings, utcnow())
            demo_companies.keep_fresh(s, settings, utcnow())  # a database that was kept: their trial and free times
    except Exception:
        log.exception("DEMO_COMPANIES: the example companies were not made")
    try:
        with new_session() as s:
            demo_companies.connect_bot(s, rt, settings)
    except Exception:
        log.exception("DEMO_TELEGRAM_TOKEN: the demo bot was not connected")


def create_app(settings: Settings | None = None, runtime: Runtime | None = None, init: bool = True) -> FastAPI:
    settings = settings or get_settings()
    rt = runtime or Runtime(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if init:
            init_db()
            _demo_companies(settings, rt)
        scheduler = Scheduler(rt, settings.scheduler_interval) if settings.scheduler_enabled else None
        if scheduler:
            scheduler.start()
        yield
        if scheduler:
            scheduler.stop()

    app = FastAPI(title="Joop AI", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.rt = rt
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        https_only=settings.secure_cookies,
        same_site="lax",
        max_age=14 * 24 * 3600,
    )
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if not request.url.path.startswith(EMBEDDABLE):  # nobody may frame the panel and click for its owner
            headers.setdefault("X-Frame-Options", "SAMEORIGIN")
            headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
        if settings.secure_cookies:  # served over https: browsers never try plain http again for a year
            headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
    app.include_router(router)
    from .saas import OwnerRequired, router as saas_router  # imported here: saas uses this module's helpers

    app.include_router(saas_router)
    from .studio import router as studio_router

    app.include_router(studio_router)
    from .placement import router as placement_router

    app.include_router(placement_router)
    from .menu import router as menu_router

    app.include_router(menu_router)
    from .booking_page import router as booking_page_router

    app.include_router(booking_page_router)
    from .audit import router as audit_router

    app.include_router(audit_router)
    from .demo import router as demo_router

    app.include_router(demo_router)
    from .followups import router as followups_router

    app.include_router(followups_router)
    from .memberships import router as memberships_router

    app.include_router(memberships_router)
    from .jobs import router as jobs_router

    app.include_router(jobs_router)
    from .stays import router as stays_router

    app.include_router(stays_router)
    from .webchat import router as webchat_router

    app.include_router(webchat_router)
    from .broadcasts import router as broadcasts_router

    app.include_router(broadcasts_router)
    from .autofill import router as autofill_router

    app.include_router(autofill_router)
    from .accounts import router as accounts_router

    app.include_router(accounts_router)
    from .media import router as media_router

    app.include_router(media_router)
    from .api import router as api_router

    app.include_router(api_router)
    from .mobile import router as mobile_router

    app.include_router(mobile_router)
    from .replies import router as replies_router

    app.include_router(replies_router)
    from .deals import router as deals_router

    app.include_router(deals_router)

    @app.exception_handler(OwnerRequired)
    async def _owner_required(_request: Request, _exc: OwnerRequired):
        return RedirectResponse("/owner/login", status_code=303)

    @app.exception_handler(LoginRequired)
    async def _login_required(_request: Request, _exc: LoginRequired):
        return RedirectResponse("/login", status_code=303)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException):
        if request.url.path.startswith("/webhooks") or request.url.path == "/health":
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        return templates.TemplateResponse(
            request,
            "error.html",
            {"request": request, "status": exc.status_code, "detail": exc.detail, "business": None, "flashes": []},
            status_code=exc.status_code,
        )

    return app
