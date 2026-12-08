"""Panel page "Отзывы и возврат": rating requests after visits and invitations to come again."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from sqlmodel import select

from .. import followups, reorders, restock
from ..db import new_session
from ..models import Booking, Service
from ..niches import get_pack
from ..timeutil import utcnow
from .app import _back, _business, _check_csrf, _flash, _render

router = APIRouter()
REVIEW_HOSTS = ("2gis.kg", "2gis.ru", "2gis.kz", "2gis.com", "goo.gl", "g.page", "google.com", "google.kg", "yandex.ru",
                "yandex.kg", "yandex.com", "instagram.com")


def _review_host_ok(url: str) -> bool:
    """https only, and the host must be one of the review sites or their subdomain (not "2gis.evil.com")."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in REVIEW_HOSTS)


def _has_visits(business) -> bool:
    """Ratings, questions before a visit and the bonus for visits need visits: a business that books a time or
    takes requests. One that only takes orders (water, groceries) has the reminder to repeat an order alone."""
    pack = get_pack(business.niche)
    return pack.has("booking") or pack.has("request")


@router.get("/panel/followups")
def followups_page(request: Request):
    with new_session() as s:
        b = _business(s, request)
        services = s.exec(select(Service).where(Service.business_id == b.id).order_by(Service.sort, Service.id)).all()
        st = followups.stats(s, b.id, utcnow() - timedelta(days=30))
        recent = s.exec(select(Booking).where(Booking.business_id == b.id, Booking.rating != None)  # noqa: E711
                        .order_by(Booking.start.desc()).limit(30)).all()
        month = utcnow() - timedelta(days=30)
        orders_back = reorders.results(s, b.id, month) if get_pack(b.niche).offers("repeat_order") else (0, 0, 0)
        stock_back = restock.results(s, b.id, month)
        return _render(request, "followups.html", "followups", b, services=services, st=st, recent=recent,
                       orders_back=orders_back, stock_back=stock_back, visits=_has_visits(b))


@router.post("/panel/followups")
async def followups_save(request: Request):
    form = await request.form()
    return await run_in_threadpool(_followups_save, request, form)


def _followups_save(request: Request, form):
    """In a worker thread: it writes to the database, and a write waits while another holds SQLite's lock. On the event
    loop that wait froze every request (tests/test_event_loop.py)."""
    _check_csrf(request, str(form.get("csrf", "")))
    with new_session() as s:
        b = _business(s, request)
        b.return_invites = bool(form.get("return_invites"))
        if _has_visits(b):  # the page of a business without visits has no such fields: a missing box is not «нет»
            b.review_requests = bool(form.get("review_requests"))
            b.intake_questions = "\n".join(line.strip()[:200] for line in str(form.get("intake_questions", "")).splitlines()
                                            if line.strip())[:1100]
            try:
                b.loyalty_every = max(0, min(int(str(form.get("loyalty_every") or 0)), 100))
            except ValueError:
                pass
            b.loyalty_reward = str(form.get("loyalty_reward", "")).strip()[:120]
            url = str(form.get("review_url", "")).strip()[:300]
            if url and not _review_host_ok(url):
                _flash(request, "Ссылка на отзывы должна вести на 2ГИС, Google Карты, Яндекс Карты или Instagram — она не сохранена.", "error")
            else:
                b.review_url = url
        s.add(b)
        for service in s.exec(select(Service).where(Service.business_id == b.id)).all():
            key = f"repeat_{service.id}"
            if key in form:
                try:
                    service.repeat_days = max(0, min(365, int(str(form.get(key) or 0))))
                except ValueError:
                    continue
                s.add(service)
        s.commit()
    _flash(request, "Сохранено.")
    return _back("/panel/followups")
