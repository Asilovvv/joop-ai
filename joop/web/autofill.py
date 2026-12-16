"""Panel: the AI drafts the price list and the FAQ from pasted text; the owner checks and adds (joop/autofill.py)."""

from __future__ import annotations

import time
from dataclasses import replace

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from sqlalchemy import func
from sqlmodel import select

from .. import autofill, sitefetch
from ..catalog import parse_price
from ..db import new_session
from ..followups import _plural
from ..models import Faq, Service
from .app import ALTEGIO_PRICES, _back, _business, _check_csrf, _flash, _render, _rt

router = APIRouter()
PER_DAY = 10
_runs: dict[int, list[float]] = {}  # business id -> times of AI drafts in the last day (per process)


@router.post("/panel/autofill")
async def autofill_preview(request: Request):
    form = await request.form()
    _check_csrf(request, str(form.get("csrf", "")))
    back = "/panel/faq" if form.get("back") == "faq" else "/panel/services"
    source = str(form.get("source", "")).strip()
    if not source:
        _flash(request, "Вставьте текст с ценами или ответами на частые вопросы.", "error")
        return _back(back)
    now = time.time()
    with new_session() as s:
        b = _business(s, request)
        recent = [t for t in _runs.get(b.id, []) if now - t < 86400]
        if len(recent) >= PER_DAY:
            _flash(request, f"ИИ разбирает текст до {PER_DAY} раз в сутки. Остальное добавьте вручную.", "error")
            return _back(back)
        _runs[b.id] = recent + [now]
    link = sitefetch.as_url(source)
    if link:  # only a link was pasted: read that page (off the event loop, no session open) and draft from its text
        source, error = await run_in_threadpool(sitefetch.fetch, _rt(request).http, link)
        if error:
            _flash(request, error, "error")
            return _back(back)
    with new_session() as s:
        b = _business(s, request)
        names = list(s.exec(select(Service.name).where(Service.business_id == b.id)).all())
        questions = list(s.exec(select(Faq.question).where(Faq.business_id == b.id)).all())
        try:
            proposal = await run_in_threadpool(autofill.propose, _rt(request).get_llm(), source, names, questions)
        except Exception:
            proposal = None
        if proposal is None:
            _flash(request, "ИИ сейчас не смог разобрать текст. Попробуйте через минуту.", "error")
            return _back(back)
        altegio = bool(b.altegio_location_id)
        if altegio and proposal.services:  # the price list is Altegio's: the next sync would switch typed rows off
            proposal = replace(proposal, services=[])
            if proposal.empty:
                _flash(request, ALTEGIO_PRICES.format(what="добавьте услуги") + " Из текста здесь добавляются только "
                       "ответы на вопросы.", "error")
                return _back(back)
        if proposal.empty:
            _flash(request, "В тексте не нашлось услуг с ценами или ответов на вопросы.", "error")
            return _back(back)
        n = proposal.dropped
        dropped = f"{n} {_plural(n, 'строку', 'строки', 'строк')}" if n else ""
        return _render(request, "autofill.html", "services", b, proposal=proposal, back=back, dropped=dropped,
                       cut=len(source) > autofill.MAX_SOURCE, max_source=autofill.MAX_SOURCE, altegio=altegio)


@router.post("/panel/autofill/save")
async def autofill_save(request: Request):
    form = await request.form()
    return await run_in_threadpool(_autofill_save, request, form)


def _autofill_save(request: Request, form):
    """In a worker thread: it writes to the database, and a write waits while another holds SQLite's lock. On the event
    loop that wait froze every request (tests/test_event_loop.py)."""
    _check_csrf(request, str(form.get("csrf", "")))
    back = "/panel/faq" if form.get("back") == "faq" else "/panel/services"

    def field(key: str, limit: int) -> str:
        return " ".join(str(form.get(key, "")).split())[:limit]

    added_services = added_faq = 0
    with new_session() as s:
        b = _business(s, request)
        have = {n.lower() for n in s.exec(select(Service.name).where(Service.business_id == b.id)).all()}
        asked = {q.lower() for q in s.exec(select(Faq.question).where(Faq.business_id == b.id)).all()}
        sort = s.exec(select(func.max(Service.sort)).where(Service.business_id == b.id)).one() or 0
        altegio = bool(b.altegio_location_id)  # the price list is Altegio's: no typed rows, as on /panel/services
        for i in range(0 if altegio else autofill.MAX_SERVICES):
            name = field(f"s{i}_name", 120)
            if not form.get(f"s{i}_on") or not name or name.lower() in have:
                continue
            price = field(f"s{i}_price", 40)
            sort += 1
            s.add(Service(business_id=b.id, name=name, name_ky=field(f"s{i}_name_ky", 120), price=price,
                          price_value=parse_price(price), note=field(f"s{i}_note", 200), sort=sort))
            have.add(name.lower())
            added_services += 1
        for i in range(autofill.MAX_FAQ):
            q, a = field(f"f{i}_q", 200), field(f"f{i}_a", 500)
            if not form.get(f"f{i}_on") or not q or not a or q.lower() in asked:
                continue
            s.add(Faq(business_id=b.id, question=q, answer=a))
            asked.add(q.lower())
            added_faq += 1
        s.commit()
    if altegio and added_faq:
        _flash(request, f"Добавлено вопросов: {added_faq}. Проверьте их в «Вопросах».")
    elif altegio and any(form.get(f"s{i}_on") for i in range(autofill.MAX_SERVICES)):
        _flash(request, ALTEGIO_PRICES.format(what="добавьте услуги"), "error")
    elif added_services or added_faq:
        _flash(request, f"Добавлено: услуг {added_services}, вопросов {added_faq}. Проверьте их в прайсе и в «Вопросах».")
    else:
        _flash(request, "Ничего не добавлено: не отмечено ни одной строки.", "error")
    return _back(back)


def reset_limits() -> None:
    """For tests."""
    _runs.clear()
