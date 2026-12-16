"""Live demo on the public site: a visitor writes to the real AI of a fictional business.

Five demo businesses (salon, clinic, cafe, school, hotel) are created on first use from the niche packs'
demo data, with slugs starting with DEMO_PREFIX. They have no subscription (so they never expire), no
staff chats (so nothing is sent anywhere) and are hidden from the founder console. Every visitor gets a
private conversation per demo business. Spending is bounded three ways: messages per visitor session,
messages per address, and messages per day for the whole site (SITE_DEMO_DAILY_LIMIT; 0 turns it off).
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlmodel import Session, select

from .. import workers
from ..agent.engine import ERROR_REPLY, handle_incoming
from ..channels.base import IncomingMessage
from ..db import new_session
from ..models import Booking, Business, Conversation, Lead, Message, Order, SignatureClick, Staff, Subscription
from ..niches import get_pack
from ..presets import create_business
from ..profile import load_profile
from ..slots import generate_slots
from ..timeutil import local_now, parse_hhmm, utcnow
from .app import _check_csrf, _rt, _settings, client_ip

log = logging.getLogger(__name__)
router = APIRouter()

DEMO_PREFIX = "site-demo-"
DEMOS = {  # key on the page -> (niche pack, shown name)
    "salon": ("beauty", "Салон «Айгерим» (демо)"),
    "clinic": ("dental", "Стоматология «Ак-Тиш» (демо)"),
    "cafe": ("restaurant", "Кафе «Ала-Тоо» (демо)"),
    "school": ("education", "Языковая школа (демо)"),
    "hotel": ("hotel", "Гостевой дом (демо)"),
}
PER_SESSION = 16  # visitor messages per browser session per day
PER_ADDRESS = 40  # per IP address per day: several people behind one office router
MAX_TEXT = 500
UNAVAILABLE = "ИИ сейчас недоступен. Попробуйте через минуту."
_by_address: dict[str, tuple[int, float]] = {}
_refreshed: dict[int, float] = {}
_answering: set[str] = set()  # the external ids of demo messages being answered now; the database may hold them
# already (the message is committed before the model is asked), so they are left out there and counted here once
_lock = threading.Lock()  # answers run in threads: a check and its count are one step, or a burst passes them all
_making = threading.Lock()  # the first visitors of a demo would each create it


def is_demo(business: Business) -> bool:
    return business.slug.startswith(DEMO_PREFIX)


def demo_business(session: Session, key: str) -> Business:
    """The demo business for a page key, created on first use; its free slots are kept a week ahead."""
    niche, name = DEMOS[key]
    slug = DEMO_PREFIX + key
    with _making:
        business = session.exec(select(Business).where(Business.slug == slug)).first()
        if business is None:
            business = create_business(session, slug=slug, name=name, password=secrets.token_urlsafe(24), niche=niche,
                                       demo=True, now_utc=utcnow())
            session.commit()
        elif time.time() - _refreshed.get(business.id, 0) > 3600:
            _refresh_slots(session, business)
        _refreshed[business.id] = time.time()
    return business


def _refresh_slots(session: Session, business: Business) -> None:
    """Visitors book demo slots and days pass: add the week ahead again (existing times are skipped)."""
    plan = load_profile(get_pack(business.niche).demo_file).get("slots")
    if not isinstance(plan, dict):
        return
    start = parse_hhmm(str(plan.get("start") or business.work_start))
    end = parse_hhmm(str(plan.get("end") or business.work_end))
    today = local_now(business.timezone, utcnow()).date()
    for member in session.exec(select(Staff).where(Staff.business_id == business.id, Staff.active == True)).all():  # noqa: E712
        generate_slots(session, business, member.id, today + timedelta(days=1), today + timedelta(days=int(plan.get("days") or 7)),
                       start, end, int(plan.get("step") or 60))
    session.commit()


def _site_messages_today(session: Session, answering: frozenset[str] | set[str] = frozenset()) -> int:
    since = utcnow() - timedelta(days=1)
    where = [Conversation.channel == "console", Conversation.chat_id.startswith("site-"), Message.role == "customer",
             Message.created_at >= since]
    if answering:
        where.append(Message.external_id.not_in(list(answering)))
    return session.exec(
        select(func.count()).select_from(Message).join(Conversation, Message.conversation_id == Conversation.id).where(*where)
    ).one()


def _address_used(ip: str, now: float) -> int:
    count, first = _by_address.get(ip, (0, now))
    if now - first > 86400:
        _by_address.pop(ip, None)
        return 0
    return count


def _limit(text: str) -> JSONResponse:
    return JSONResponse({"error": text}, status_code=429)


def _take_address(ip: str, now: float) -> bool:
    """Counts one message from this address, if it is under its limit."""
    with _lock:
        if _address_used(ip, now) >= PER_ADDRESS:
            return False
        count, first = _by_address.get(ip, (0, now))
        _by_address[ip] = (count + 1, first)
        return True


def _give_back_address(ip: str) -> None:
    """A message that was not answered (refused, failed) does not count."""
    with _lock:
        count, first = _by_address.get(ip, (0, 0.0))
        if count > 0:
            _by_address[ip] = (count - 1, first)

def _forget_failed_exchange(session: Session, business_id: int, chat_id: str, after_message: int) -> None:
    """Deletes the messages of one chat stored after `after_message` (the visitor's failed question)."""
    conv = session.exec(select(Conversation).where(Conversation.business_id == business_id, Conversation.channel == "console",
                                                   Conversation.chat_id == chat_id)).first()
    if conv is None:
        return
    for message in session.exec(select(Message).where(Message.conversation_id == conv.id, Message.id > after_message)).all():
        session.delete(message)
    session.commit()


def _answer(get_llm, key: str, token: str, text: str, limit: int):
    """The demo's answer, or the response that refuses it. Runs in a worker thread: it waits on the model, which on
    the event loop froze every other request of the server."""
    chat_id = f"site-{key}-{token}"
    external_id = f"console:{chat_id}:{secrets.token_hex(6)}"
    with new_session() as s:
        with _lock:
            if _site_messages_today(s, _answering) + len(_answering) >= limit:
                return _limit("Демо сегодня очень популярно и лимит исчерпан. Попробуйте завтра или зарегистрируйтесь.")
            _answering.add(external_id)
        try:
            business = demo_business(s, key)
            incoming = IncomingMessage("console", chat_id, "text", text, "Гость", external_id)
            last_message = s.exec(select(func.max(Message.id))).one() or 0
            outcome = handle_incoming(s, business, incoming, get_llm)
            if outcome.reply == ERROR_REPLY:
                # The model failed. A customer of a real business is told «передал ваше сообщение администратору» and
                # staff get the request; a visitor of the site has no administrator to wait for, and is told the truth.
                # The visitor's message was stored before the model was asked: it is taken out again, so that it uses
                # up neither the site's daily limit nor the founder's count of customers left without an answer.
                s.rollback()
                _forget_failed_exchange(s, business.id, chat_id, last_message)
                return JSONResponse({"error": UNAVAILABLE}, status_code=503)
            s.commit()
        except Exception:
            s.rollback()
            log.exception("Site demo failed for %s", key)
            return JSONResponse({"error": UNAVAILABLE}, status_code=503)
        finally:
            with _lock:
                _answering.discard(external_id)
    return outcome


@router.post("/demo/chat")
async def demo_chat(request: Request):
    limit = _settings(request).site_demo_daily_limit
    if limit <= 0:
        raise HTTPException(status_code=404)
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(status_code=400)
    _check_csrf(request, str(data.get("csrf", "")))
    key, text = str(data.get("key", "")), str(data.get("text", "")).strip()[:MAX_TEXT]
    if key not in DEMOS or not text:
        raise HTTPException(status_code=400)

    now_s, ip = time.time(), client_ip(request)
    day = local_now(None).strftime("%Y-%m-%d")  # the day in Bishkek, not on the server clock
    if request.session.get("demo_day") != day:
        request.session["demo_day"], request.session["demo_used"] = day, 0
    if int(request.session.get("demo_used", 0)) >= PER_SESSION:
        return _limit("Демо-сообщения на сегодня закончились. Зарегистрируйтесь — в своей панели можно проверить ИИ на ваших ценах.")
    if not _take_address(ip, now_s):
        return _limit("С этого адреса сегодня уже много сообщений. Попробуйте завтра или зарегистрируйтесь.")
    token = request.session.get("demo_chat") or secrets.token_hex(8)
    request.session["demo_chat"] = token

    outcome = None
    try:
        outcome = await workers.run(_answer, _rt(request).get_llm, key, token, text, limit)
    finally:
        if outcome is None or isinstance(outcome, JSONResponse):
            _give_back_address(ip)
    if isinstance(outcome, JSONResponse):
        return outcome

    request.session["demo_used"] = int(request.session.get("demo_used", 0)) + 1
    request.session["demo_tried"] = True  # a sign-up from this browser counts as one after the demo
    notes = [n.splitlines()[0] for n in outcome.admin_notes][:3]
    return JSONResponse({"reply": outcome.reply or "", "notes": notes,
                         "left": PER_SESSION - int(request.session["demo_used"])})


@router.post("/demo/reset")
async def demo_reset(request: Request):
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(status_code=400)
    _check_csrf(request, str(data.get("csrf", "")))
    request.session["demo_chat"] = secrets.token_hex(8)  # a fresh conversation; the old one stays for stats
    return JSONResponse({"ok": True})


# --- the site funnel for the founder console -------------------------------------------------------


@dataclass
class Funnel:
    visitors: int  # browsers that wrote to the demo at least once
    messages: int
    actions: int  # bookings, orders and requests the demo made: visitors who went all the way
    cost_usd: float
    signups: int  # self-serve sign-ups in the same period
    after_demo: int  # of them, from a browser that used the demo first
    ai_clicks: int = 0  # visits through the «отвечает Joop AI» signature of free businesses
    ai_signups: int = 0  # sign-ups that came that way

    @property
    def conversion(self) -> int | None:
        """Per cent of demo visitors who signed up; None until anyone tried the demo."""
        return round(100 * self.after_demo / self.visitors) if self.visitors else None


RECENT_SHOWN = 20  # demo messages listed in the founder console
RECENT_SCANNED = 2000  # messages scanned for the Kyrgyz share; the demo's daily limit keeps 30 days below this


@dataclass
class DemoQuestion:
    at: datetime  # local time in Bishkek
    demo: str  # the demo business it was written to
    text: str
    kyrgyz: bool


@dataclass
class DemoQuestions:
    """What site visitors actually ask the demo: real demand, in their own words and language."""

    items: list[DemoQuestion]  # newest first
    total: int  # visitor messages in the period (up to RECENT_SCANNED)
    kyrgyz: int  # of them, written mostly in Kyrgyz

    @property
    def kyrgyz_pct(self) -> int | None:
        return round(100 * self.kyrgyz / self.total) if self.total else None


def recent_questions(session: Session, since: datetime) -> DemoQuestions:
    from ..lang import is_kyrgyz_message
    from ..timeutil import utc_to_local

    names = {b.id: b.name.replace(" (демо)", "") for b in session.exec(
        select(Business).where(Business.slug.startswith(DEMO_PREFIX))).all()}
    if not names:
        return DemoQuestions([], 0, 0)
    rows = session.exec(select(Message.business_id, Message.created_at, Message.text).where(
        Message.business_id.in_(list(names)), Message.role == "customer", Message.created_at >= since,
    ).order_by(Message.created_at.desc(), Message.id.desc()).limit(RECENT_SCANNED)).all()
    flags = [is_kyrgyz_message(text or "") for _, _, text in rows]
    items = [DemoQuestion(utc_to_local(at, None), names.get(bid, ""), text or "", ky)
             for (bid, at, text), ky in zip(rows[:RECENT_SHOWN], flags)]
    return DemoQuestions(items, len(rows), sum(flags))


def funnel(session: Session, since: datetime) -> Funnel:
    ids = list(session.exec(select(Business.id).where(Business.slug.startswith(DEMO_PREFIX))).all())
    convs = session.exec(select(Conversation.chat_id).where(
        Conversation.business_id.in_(ids), Conversation.chat_id.startswith("site-"), Conversation.created_at >= since)).all() if ids else []
    visitors = {c.rsplit("-", 1)[-1] for c in convs}  # site-<key>-<browser token>: one browser may try several
    messages = cost = actions = 0
    if ids:
        messages = session.exec(select(func.count()).select_from(Message).where(
            Message.business_id.in_(ids), Message.role == "customer", Message.created_at >= since)).one()
        cost = session.exec(select(func.coalesce(func.sum(Message.cost_usd), 0.0)).where(
            Message.business_id.in_(ids), Message.created_at >= since)).one()
        for model in (Booking, Order, Lead):
            actions += session.exec(select(func.count()).select_from(model).where(
                model.business_id.in_(ids), model.created_at >= since)).one()
    sources = session.exec(select(Subscription.source).where(
        Subscription.source.in_(["signup", "signup-demo", "signup-ai"]), Subscription.created_at >= since)).all()
    ai_clicks = session.exec(select(func.count()).select_from(SignatureClick).where(SignatureClick.created_at >= since)).one()
    return Funnel(visitors=len(visitors), messages=messages, actions=actions, cost_usd=float(cost or 0),
                  signups=len(sources), after_demo=sum(1 for x in sources if x == "signup-demo"),
                  ai_clicks=ai_clicks, ai_signups=sum(1 for x in sources if x == "signup-ai"))
