"""Panel section «Сделки»: the board of deal stages (joop/deals.py holds every rule; this file only reads forms and
answers). The niches whose sales take weeks and a manager have it (pack feature `deals`); the stages' settings are
the owner's (app.OWNER_ONLY), the daily moves are everybody's."""

from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlmodel import Session

from .. import deals
from ..db import new_session
from ..models import Business, Conversation, Deal, DealStage, Lead, PanelUser
from ..niches import get_pack
from ..stats import TEST_CHANNEL, test_conversations
from ..timeutil import utcnow
from .app import _back, _business, _check_csrf, _flash, _is_owner, _own, _render, _who

router = APIRouter()


def _panel_business(s: Session, request: Request) -> Business:
    b = _business(s, request)
    if not get_pack(b.niche).offers("deals"):
        raise HTTPException(status_code=404)
    return b


def _number(value: str) -> int | None:
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


def _user(s: Session, b: Business, value: str) -> PanelUser | None:
    """The staff login named by the form (its own, or 404), or None: the owner."""
    user_id = _number(value)
    return _own(s, PanelUser, user_id, b.id) if user_id else None


def _stage(s: Session, b: Business, value: str) -> DealStage | None:
    stage_id = _number(value)
    return _own(s, DealStage, stage_id, b.id) if stage_id else None


def _wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


def _columns_json(s: Session, b: Business, everything: bool) -> list[dict]:
    _board, columns = deals.board(s, b, utcnow(), everything=everything)
    return [{"id": c.stage.id, "count": c.count, "sum": deals.money_line(c.totals), "no_amount": c.no_amount} for c in columns]


# --- the stages (owner) ---------------------------------------------------------------------------------


@router.get("/panel/deals/settings")
def deal_settings(request: Request):
    with new_session() as s:
        b = _panel_business(s, request)
        board = deals.pipeline_of(s, b)
        rows = deals.stages(s, board)
        s.commit()
        return _render(request, "deal_settings.html", "deals", b, stages=rows, counts=deals.stage_counts(s, b),
                       open_count=sum(1 for r in rows if r.kind == "open"), kind_words=deals.KIND_WORDS, max_stages=deals.MAX_STAGES)


@router.post("/panel/deals/settings")
def stage_add(request: Request, name: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _panel_business(s, request)
        try:
            stage = deals.add_stage(s, b, name)
        except deals.DealError as e:
            _flash(request, str(e), "error")
            return _back("/panel/deals/settings")
        s.commit()
        _flash(request, f"Этап «{stage.name}» добавлен перед закрывающими.")
    return _back("/panel/deals/settings")


@router.post("/panel/deals/settings/{stage_id:int}")
def stage_rename(request: Request, stage_id: int, name: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _panel_business(s, request)
        stage = _own(s, DealStage, stage_id, b.id)
        try:
            deals.rename_stage(s, b, stage, name)
        except deals.DealError as e:
            _flash(request, str(e), "error")
            return _back("/panel/deals/settings")
        s.commit()
    _flash(request, "Название этапа сохранено.")
    return _back("/panel/deals/settings")


def _shift(request: Request, stage_id: int, step: int, csrf: str):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _panel_business(s, request)
        stage = _own(s, DealStage, stage_id, b.id)
        if deals.shift_stage(s, b, stage, step):
            s.commit()
    return _back("/panel/deals/settings")


@router.post("/panel/deals/settings/{stage_id:int}/up")
def stage_up(request: Request, stage_id: int, csrf: str = Form("")):
    return _shift(request, stage_id, -1, csrf)


@router.post("/panel/deals/settings/{stage_id:int}/down")
def stage_down(request: Request, stage_id: int, csrf: str = Form("")):
    return _shift(request, stage_id, 1, csrf)


@router.post("/panel/deals/settings/{stage_id:int}/delete")
def stage_delete(request: Request, stage_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _panel_business(s, request)
        stage = _own(s, DealStage, stage_id, b.id)
        name = stage.name
        try:
            deals.delete_stage(s, b, stage)
        except deals.DealError as e:
            _flash(request, str(e), "error")
            return _back("/panel/deals/settings")
        s.commit()
    _flash(request, f"Этап «{name}» удалён.")
    return _back("/panel/deals/settings")


# --- the board ------------------------------------------------------------------------------------------


@router.get("/panel/deals")
def deals_page(request: Request, closed: str = ""):
    with new_session() as s:
        b = _panel_business(s, request)
        now = utcnow()
        board, columns = deals.board(s, b, now, everything=closed == "all")
        summary = deals.summary(s, b, now)
        users = deals.responsible(s, b)
        s.commit()  # the board made on first use
        return _render(request, "deals.html", "deals", b, columns=columns, summary=summary, now=now,
                       open_stages=[c.stage for c in columns if c.stage.kind == "open"], users=users,
                       user_names={u.id: u.name for u in users}, currencies=deals.CURRENCIES,
                       currency=deals.default_currency(s, b), money=deals.money, money_line=deals.money_line,
                       age=deals.age_days, closed_all=closed == "all", closed_days=deals.CLOSED_DAYS)


@router.post("/panel/deals")
def deal_add(request: Request, title: str = Form(""), amount: str = Form(""), currency: str = Form("KGS"),
             customer_name: str = Form(""), customer_phone: str = Form(""), description: str = Form(""),
             stage_id: str = Form(""), user_id: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _panel_business(s, request)
        stage, user = _stage(s, b, stage_id), _user(s, b, user_id)  # another business's row: 404 before anything is read
        try:
            deal = deals.create(s, b, title=title, amount=deals.parse_amount(amount), currency=currency, customer_name=customer_name,
                                customer_phone=customer_phone, description=description, stage=stage, user=user,
                                who=_who(request), now_utc=utcnow())
        except deals.DealError as e:
            _flash(request, str(e), "error")
            return _back("/panel/deals")
        s.commit()
        _flash(request, f"Сделка «{deal.title}» добавлена.")
    return _back("/panel/deals")


@router.post("/panel/deals/from-lead/{lead_id:int}")
def deal_from_lead(request: Request, lead_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _panel_business(s, request)
        lead = _own(s, Lead, lead_id, b.id)
        try:
            deal, made = deals.from_lead(s, b, lead, who=_who(request), now_utc=utcnow())
        except deals.DealError as e:
            _flash(request, str(e), "error")
            return _back("/panel/leads")
        s.commit()
        if made:
            _flash(request, "Сделка создана из заявки. Укажите сумму и ответственного.")
        return _back(f"/panel/deals/{deal.id}")


# --- one deal -------------------------------------------------------------------------------------------


@router.get("/panel/deals/{deal_id:int}")
def deal_page(request: Request, deal_id: int):
    with new_session() as s:
        b = _panel_business(s, request)
        deal = _own(s, Deal, deal_id, b.id)
        board = deals.pipeline_of(s, b)
        rows = deals.stages(s, board)
        stage = next((r for r in rows if r.id == deal.stage_id), None)
        users = deals.responsible(s, b)
        conv = s.get(Conversation, deal.conversation_id) if deal.conversation_id else None
        s.commit()
        return _render(request, "deal.html", "deals", b, deal=deal, stage=stage, stages=rows, users=users,
                       user=s.get(PanelUser, deal.user_id) if deal.user_id else None, history=deals.history(s, deal),
                       currencies=deals.CURRENCIES, money=deals.money, conversation=conv if conv and conv.business_id == b.id else None,
                       won=deals.first_of(s, board, "won"), lost=deals.first_of(s, board, "lost"), age=deals.age_days(deal, utcnow()))


@router.post("/panel/deals/{deal_id:int}")
def deal_save(request: Request, deal_id: int, title: str = Form(""), amount: str = Form(""), currency: str = Form("KGS"),
              customer_name: str = Form(""), customer_phone: str = Form(""), description: str = Form(""),
              user_id: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _panel_business(s, request)
        deal, user = _own(s, Deal, deal_id, b.id), _user(s, b, user_id)
        try:
            changes = deals.update(s, b, deal, title=title, amount=deals.parse_amount(amount), currency=currency,
                                   customer_name=customer_name, customer_phone=customer_phone, description=description,
                                   user=user, who=_who(request), now_utc=utcnow())
        except deals.DealError as e:
            _flash(request, str(e), "error")
            return _back(f"/panel/deals/{deal_id}")
        s.commit()
    _flash(request, "Сохранено." if changes else "Изменений нет.")
    return _back(f"/panel/deals/{deal_id}")


@router.post("/panel/deals/{deal_id:int}/move")
def deal_move(request: Request, deal_id: int, stage_id: int = Form(...), position: str = Form(""), lost_reason: str = Form(""),
              to: str = Form(""), closed: str = Form(""), csrf: str = Form("")):
    """From the board (a drag, or the card's list) and from the deal's page. The board's script asks for JSON: the
    columns' new counts and sums, counted here."""
    _check_csrf(request, csrf)
    back = f"/panel/deals/{deal_id}" if to == "deal" else "/panel/deals"
    with new_session() as s:
        b = _panel_business(s, request)
        deal, stage = _own(s, Deal, deal_id, b.id), _own(s, DealStage, stage_id, b.id)
        try:
            event = deals.move(s, b, deal, stage, who=_who(request), now_utc=utcnow(), position=_number(position),
                               lost_reason=lost_reason)
        except deals.DealError as e:
            if _wants_json(request):
                return JSONResponse({"error": str(e)}, status_code=400)
            _flash(request, str(e), "error")
            return _back(back)
        s.commit()
        if _wants_json(request):
            return JSONResponse({"ok": True, "columns": _columns_json(s, b, everything=closed == "all")})
        if event is not None:
            _flash(request, f"«{deal.title}»: {event.text}.")
    return _back(back)


@router.post("/panel/deals/{deal_id:int}/note")
def deal_note(request: Request, deal_id: int, text: str = Form(""), csrf: str = Form("")):
    _check_csrf(request, csrf)
    with new_session() as s:
        b = _panel_business(s, request)
        deal = _own(s, Deal, deal_id, b.id)
        try:
            deals.add_note(s, b, deal, text, who=_who(request), now_utc=utcnow())
        except deals.DealError as e:
            _flash(request, str(e), "error")
            return _back(f"/panel/deals/{deal_id}")
        s.commit()
    return _back(f"/panel/deals/{deal_id}")


@router.post("/panel/deals/{deal_id:int}/delete")
def deal_delete(request: Request, deal_id: int, csrf: str = Form("")):
    _check_csrf(request, csrf)
    if not _is_owner(request):
        raise HTTPException(status_code=403, detail="Удалить сделку может только владелец.")
    with new_session() as s:
        b = _panel_business(s, request)
        deal = _own(s, Deal, deal_id, b.id)
        title = deal.title
        deals.delete(s, b, deal)
        s.commit()
    _flash(request, f"Сделка «{title}» удалена вместе с историей.")
    return _back("/panel/deals")


def leads_with_deals(s: Session, b: Business, leads: list[Lead]) -> dict[int, int]:
    """For «Заявки»: which requests already have a deal (a link instead of «В сделку»)."""
    if not get_pack(b.niche).offers("deals"):
        return {}
    return deals.deal_of_lead(s, b, [lead.id for lead in leads])


def from_test_chats(s: Session, b: Business, leads: list[Lead]) -> set[int]:
    """Requests from a test chat: no «В сделку» button, the board counts real customers only."""
    if not get_pack(b.niche).offers("deals"):
        return set()
    tests = set(s.exec(test_conversations(b.id)).all())
    return {lead.id for lead in leads if lead.channel == TEST_CHANNEL or lead.conversation_id in tests}
