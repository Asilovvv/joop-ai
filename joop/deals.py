"""Deals: sales that take weeks and a manager — a flat shown three times, a wholesale batch, a banquet for 200.

The AI answers and books; a sale like that is moved along by people. This module is the one place that knows its
rules, so the panel (joop/web/deals.py) and, later, the owner's app run the same code:

- a business gets its board on first use: four open stages, one «won» and one «lost» (renamed and added in the panel);
- every action is checked here: a stage belongs to the business and to the deal's board; a closing stage closes the
  deal (closed_at), moving it back to work opens it again; a stage that still holds deals is not deleted; a board always
  keeps at least one open, one won and one lost stage;
- sums are counted here, per currency, never typed by a person;
- a request from a test chat never becomes a deal (joop/stats.py): the board counts real customers only.

The AI does not read deals: nothing here reaches a prompt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlmodel import Session, func, select

from .models import Business, Conversation, Deal, DealEvent, DealPipeline, DealStage, Lead, PanelUser
from .stats import TEST_CHANNEL, is_test
from .timeutil import local_to_utc, utc_to_local

KINDS = ("open", "won", "lost")
KIND_ORDER = {kind: i for i, kind in enumerate(KINDS)}
DEFAULT_STAGES = (("Новая", "open"), ("В работе", "open"), ("Предложение", "open"), ("Переговоры", "open"),
                  ("Успешно", "won"), ("Отказ", "lost"))
KIND_WORDS = {"open": "в работе", "won": "успешно", "lost": "отказ"}
CURRENCIES = {"KGS": "сом", "USD": "$", "EUR": "€", "RUB": "₽", "KZT": "₸"}
MAX_STAGES = 12
NAME_LIMIT, TITLE_LIMIT, TEXT_LIMIT, PHONE_LIMIT = 40, 120, 1000, 40
AMOUNT_LIMIT = 10**12
CLOSED_DAYS = 30  # a won or lost deal stays on the board this long; older ones open with «показать все»
_SPACES = re.compile(r"[\s\u00a0\u202f\u2009]+")  # a space, a no-break space, a narrow one, a thin one
NBSP = "\u00a0"  # inside a sum and before its sign


class DealError(ValueError):
    """A rule the person broke, said in their words: shown as is."""


# --- the board ------------------------------------------------------------------------------------------


def pipeline_of(session: Session, business: Business) -> DealPipeline:
    """The business's board, made on first use; a board missing a kind of stage gets it back."""
    board = session.exec(select(DealPipeline).where(DealPipeline.business_id == business.id).order_by(DealPipeline.id)).first()
    if board is None:
        board = DealPipeline(business_id=business.id)
        session.add(board)
        session.flush()
        for i, (name, kind) in enumerate(DEFAULT_STAGES):
            session.add(DealStage(business_id=business.id, pipeline_id=board.id, name=name, kind=kind, sort=i))
        session.flush()
        return board
    have = {s.kind for s in stages(session, board)}
    for name, kind in DEFAULT_STAGES:
        if kind not in have:
            session.add(DealStage(business_id=business.id, pipeline_id=board.id, name=name, kind=kind, sort=len(DEFAULT_STAGES)))
            have.add(kind)
    session.flush()
    return board


def stages(session: Session, board: DealPipeline) -> list[DealStage]:
    """Columns in board order: the open stages as the owner placed them, then «won», then «lost»."""
    rows = session.exec(select(DealStage).where(DealStage.pipeline_id == board.id, DealStage.business_id == board.business_id)).all()
    return sorted(rows, key=lambda s: (KIND_ORDER.get(s.kind, 0), s.sort, s.id))


def first_of(session: Session, board: DealPipeline, kind: str) -> DealStage:
    return next(s for s in stages(session, board) if s.kind == kind)


@dataclass
class Column:
    stage: DealStage
    deals: list[Deal] = field(default_factory=list)
    totals: list[tuple[str, int]] = field(default_factory=list)  # (currency, sum) of the deals with an amount
    no_amount: int = 0  # deals whose amount is not known yet
    hidden: int = 0  # won or lost deals closed more than CLOSED_DAYS ago, not shown on the board

    @property
    def count(self) -> int:
        return len(self.deals)


def totals(deals: list[Deal]) -> list[tuple[str, int]]:
    """Sums by currency, in the order of CURRENCIES: «450 000 сом · 78 000 $», never one number for two currencies."""
    sums: dict[str, int] = {}
    for d in deals:
        if d.amount is not None:
            sums[d.currency] = sums.get(d.currency, 0) + d.amount
    order = list(CURRENCIES)
    return sorted(sums.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order))


def board(session: Session, business: Business, now_utc: datetime, everything: bool = False) -> tuple[DealPipeline, list[Column]]:
    """The columns with their deals (top first) and sums. Closed columns show the last CLOSED_DAYS unless `everything`."""
    board_row = pipeline_of(session, business)
    columns = [Column(stage=s) for s in stages(session, board_row)]
    by_stage = {c.stage.id: c for c in columns}
    deals = session.exec(select(Deal).where(Deal.business_id == business.id, Deal.stage_id.in_(list(by_stage)))
                         .order_by(Deal.sort, Deal.id.desc())).all()
    since = now_utc - timedelta(days=CLOSED_DAYS)
    for d in deals:
        col = by_stage[d.stage_id]
        if col.stage.kind != "open" and not everything and (d.closed_at or d.updated_at) < since:
            col.hidden += 1
            continue
        col.deals.append(d)
    for col in columns:
        col.totals = totals(col.deals)
        col.no_amount = sum(1 for d in col.deals if d.amount is None)
    return board_row, columns


@dataclass
class Summary:
    open_count: int
    open_totals: list[tuple[str, int]]
    won_count: int  # this calendar month, in the business's time zone
    won_totals: list[tuple[str, int]]
    lost_count: int


def summary(session: Session, business: Business, now_utc: datetime) -> Summary:
    board_row = pipeline_of(session, business)
    kinds = {s.id: s.kind for s in stages(session, board_row)}
    deals = session.exec(select(Deal).where(Deal.business_id == business.id, Deal.stage_id.in_(list(kinds)))).all()
    local = utc_to_local(now_utc, business.timezone)
    month_start = local_to_utc(local.replace(day=1, hour=0, minute=0, second=0, microsecond=0), business.timezone)
    open_deals = [d for d in deals if kinds[d.stage_id] == "open"]
    won = [d for d in deals if kinds[d.stage_id] == "won" and d.closed_at and d.closed_at >= month_start]
    lost = [d for d in deals if kinds[d.stage_id] == "lost" and d.closed_at and d.closed_at >= month_start]
    return Summary(len(open_deals), totals(open_deals), len(won), totals(won), len(lost))


# --- money and words ------------------------------------------------------------------------------------


def money(amount: int | None, currency: str) -> str:
    """«78 000 $» with no-break spaces: a phone's narrow column never splits a sum across two lines."""
    if amount is None:
        return "сумма не указана"
    sign = CURRENCIES.get(currency, currency)
    return f"{amount:,}".replace(",", NBSP) + NBSP + sign


def money_line(sums: list[tuple[str, int]]) -> str:
    return " · ".join(money(amount, currency) for currency, amount in sums)


def parse_amount(text: str) -> int | None:
    """«150 000», «150000», «150 000 сом» → 150000; empty → None (not known yet). Anything else is the person's to fix."""
    value = _SPACES.sub("", text or "")
    for word in ("сом", "сомов", "$", "usd", "kgs"):
        if value.lower().endswith(word):
            value = value[: -len(word)]
    if not value:
        return None
    if not value.isdigit():
        raise DealError("Сумма — целое число, например 150 000.")
    amount = int(value)
    if amount >= AMOUNT_LIMIT:
        raise DealError("Сумма слишком большая: проверьте число.")
    return amount


def age_days(deal: Deal, now_utc: datetime) -> int:
    return max(0, (now_utc - deal.created_at).days)


def default_currency(session: Session, business: Business) -> str:
    """The currency of the business's last deal: an agency that sells in dollars is not asked every time."""
    last = session.exec(select(Deal.currency).where(Deal.business_id == business.id).order_by(Deal.id.desc())).first()
    return last if last in CURRENCIES else "KGS"


def responsible(session: Session, business: Business) -> list[PanelUser]:
    """Staff logins a deal can be given to (joop/web/accounts.py); none means the owner handles every deal."""
    return list(session.exec(select(PanelUser).where(PanelUser.business_id == business.id, PanelUser.active == True)  # noqa: E712
                             .order_by(PanelUser.name)).all())


def _text(value: str, limit: int) -> str:
    return (value or "").strip()[:limit]


def _user(session: Session, business: Business, user: PanelUser | None) -> int | None:
    if user is None:
        return None
    if user.business_id != business.id:
        raise LookupError("not this business's login")
    if not user.active:
        raise DealError("Этот сотрудник отключён: выберите другого.")
    return user.id


def _mine(business: Business, *rows) -> None:
    """Every row an action touches is the business's own; the web layer has answered 404 before, this is the floor."""
    for row in rows:
        if row is not None and row.business_id != business.id:
            raise LookupError(f"{type(row).__name__} of another business")


def _event(session: Session, deal: Deal, kind: str, text: str, who: str, now_utc: datetime) -> DealEvent:
    event = DealEvent(business_id=deal.business_id, deal_id=deal.id, kind=kind, text=text[:TEXT_LIMIT], who=who, created_at=now_utc)
    session.add(event)
    return event


def _top_sort(session: Session, stage: DealStage) -> int:
    lowest = session.exec(select(func.min(Deal.sort)).where(Deal.stage_id == stage.id)).one()
    return (lowest if lowest is not None else 1) - 1


# --- deals ----------------------------------------------------------------------------------------------


def create(session: Session, business: Business, *, title: str, who: str, now_utc: datetime, amount: int | None = None,
           currency: str = "KGS", customer_name: str = "", customer_phone: str = "", description: str = "",
           stage: DealStage | None = None, user: PanelUser | None = None, lead: Lead | None = None,
           conversation_id: int | None = None) -> Deal:
    board_row = pipeline_of(session, business)
    _mine(business, stage, user, lead)
    stage = stage or first_of(session, board_row, "open")
    if stage.pipeline_id != board_row.id:
        raise DealError("Этап не с этой доски.")
    if stage.kind != "open":
        raise DealError("Новая сделка начинается в одном из рабочих этапов.")
    if currency not in CURRENCIES:
        raise DealError("Выберите валюту из списка.")
    title = _text(title, TITLE_LIMIT) or _text(customer_name, TITLE_LIMIT)
    if not title:
        raise DealError("Назовите сделку: что продаём или кому, например «2-комнатная на Джале для Айгуль».")
    if amount is not None and not 0 <= amount < AMOUNT_LIMIT:
        raise DealError("Сумма слишком большая: проверьте число.")
    deal = Deal(business_id=business.id, stage_id=stage.id, title=title, amount=amount, currency=currency,
                customer_name=_text(customer_name, TITLE_LIMIT), customer_phone=_text(customer_phone, PHONE_LIMIT),
                description=_text(description, TEXT_LIMIT), user_id=_user(session, business, user),
                lead_id=lead.id if lead else None, conversation_id=conversation_id, sort=_top_sort(session, stage),
                created_by=who, created_at=now_utc, updated_at=now_utc)
    session.add(deal)
    session.flush()
    _event(session, deal, "created", f"Создана в этапе «{stage.name}»" + (" из заявки клиента" if lead else ""), who, now_utc)
    return deal


def is_test_lead(session: Session, lead: Lead) -> bool:
    if lead.channel == TEST_CHANNEL:
        return True
    return lead.conversation_id is not None and is_test(session.get(Conversation, lead.conversation_id))


def deal_of_lead(session: Session, business: Business, lead_ids: list[int]) -> dict[int, int]:
    """Lead id → the deal made from it, for the «Заявки» page."""
    if not lead_ids:
        return {}
    rows = session.exec(select(Deal.lead_id, Deal.id).where(Deal.business_id == business.id, Deal.lead_id.in_(lead_ids))
                        .order_by(Deal.id)).all()
    return {lead_id: deal_id for lead_id, deal_id in rows}


def from_lead(session: Session, business: Business, lead: Lead, *, who: str, now_utc: datetime) -> tuple[Deal, bool]:
    """A request becomes a deal with its customer, what they asked for and their dialogue. Once: a second click opens
    the deal made by the first. Returns the deal and whether it is new."""
    _mine(business, lead)
    made = session.exec(select(Deal).where(Deal.business_id == business.id, Deal.lead_id == lead.id).order_by(Deal.id)).first()
    if made is not None:
        return made, False
    if is_test_lead(session, lead):
        raise DealError("Заявка из тестового чата в сделки не попадает: на доске только настоящие клиенты.")
    title = _text(lead.summary, TITLE_LIMIT) or _text(lead.customer_name, TITLE_LIMIT) or "Заявка клиента"
    deal = create(session, business, title=title, who=who, now_utc=now_utc, currency=default_currency(session, business),
                  customer_name=lead.customer_name, customer_phone=lead.customer_phone, description=lead.details, lead=lead,
                  conversation_id=lead.conversation_id)
    return deal, True


def update(session: Session, business: Business, deal: Deal, *, title: str, amount: int | None, currency: str,
           customer_name: str, customer_phone: str, description: str, user: PanelUser | None, who: str,
           now_utc: datetime) -> list[str]:
    """Saves the card. Returns what changed in words, the same lines the history keeps."""
    _mine(business, deal, user)
    title = _text(title, TITLE_LIMIT)
    if not title:
        raise DealError("У сделки должно быть название.")
    if currency not in CURRENCIES:
        raise DealError("Выберите валюту из списка.")
    if amount is not None and not 0 <= amount < AMOUNT_LIMIT:
        raise DealError("Сумма слишком большая: проверьте число.")
    user_id = _user(session, business, user)
    changes = []
    if (amount, currency) != (deal.amount, deal.currency):
        changes.append(f"Сумма: {money(deal.amount, deal.currency)} → {money(amount, currency)}")
    if user_id != deal.user_id:
        changes.append("Ответственный: " + (user.name if user else "владелец"))
    fields = {"title": title, "customer_name": _text(customer_name, TITLE_LIMIT), "customer_phone": _text(customer_phone, PHONE_LIMIT),
              "description": _text(description, TEXT_LIMIT)}
    if any(getattr(deal, k) != v for k, v in fields.items()):
        changes.append("Изменены данные сделки")
    if not changes:
        return []
    for k, v in fields.items():
        setattr(deal, k, v)
    deal.amount, deal.currency, deal.user_id, deal.updated_at = amount, currency, user_id, now_utc
    session.add(deal)
    for line in changes:
        _event(session, deal, "edited", line, who, now_utc)
    return changes


def move(session: Session, business: Business, deal: Deal, stage: DealStage, *, who: str, now_utc: datetime,
         position: int | None = None, lost_reason: str = "") -> DealEvent | None:
    """To another column (or another place in its own). A won or lost stage closes the deal; back to work opens it.
    Returns the history line, or None when only the place in the column changed."""
    _mine(business, deal, stage)
    current = session.get(DealStage, deal.stage_id)
    if current is None or stage.pipeline_id != current.pipeline_id:
        raise DealError("Этап не с этой доски.")
    if position is not None:
        _place(session, deal, stage, position)
    elif stage.id != deal.stage_id:
        deal.sort = _top_sort(session, stage)
    if stage.id == deal.stage_id:
        session.add(deal)
        return None
    reason = _text(lost_reason, 300)
    deal.stage_id, deal.updated_at = stage.id, now_utc
    if stage.kind == "open":
        kind, text = ("reopened", f"Снова в работе: «{current.name}» → «{stage.name}»") if current.kind != "open" \
            else ("moved", f"«{current.name}» → «{stage.name}»")
        deal.closed_at, deal.lost_reason = None, ""
    elif stage.kind == "won":
        kind, text = "won", f"Успешно: «{current.name}» → «{stage.name}»"
        deal.closed_at, deal.lost_reason = now_utc, ""
    else:
        kind, text = "lost", f"Отказ: «{current.name}» → «{stage.name}»" + (f". Причина: {reason}" if reason else "")
        deal.closed_at, deal.lost_reason = now_utc, reason
    session.add(deal)
    return _event(session, deal, kind, text, who, now_utc)


def _place(session: Session, deal: Deal, stage: DealStage, position: int) -> None:
    """Puts the deal at `position` (0 is the top) of the stage's column; the others keep their order."""
    others = [d for d in session.exec(select(Deal).where(Deal.stage_id == stage.id, Deal.business_id == deal.business_id)
                                      .order_by(Deal.sort, Deal.id.desc())).all() if d.id != deal.id]
    position = max(0, min(position, len(others)))
    others.insert(position, deal)
    for i, d in enumerate(others):
        d.sort = i
        session.add(d)


def add_note(session: Session, business: Business, deal: Deal, text: str, *, who: str, now_utc: datetime) -> DealEvent:
    _mine(business, deal)
    text = _text(text, TEXT_LIMIT)
    if not text:
        raise DealError("Заметка пустая.")
    deal.updated_at = now_utc
    session.add(deal)
    return _event(session, deal, "note", text, who, now_utc)


def history(session: Session, deal: Deal) -> list[DealEvent]:
    return list(session.exec(select(DealEvent).where(DealEvent.deal_id == deal.id, DealEvent.business_id == deal.business_id)
                             .order_by(DealEvent.created_at.desc(), DealEvent.id.desc())).all())


def delete(session: Session, business: Business, deal: Deal) -> None:
    """The deal and its history. The history goes first: nothing tells the session that a line points to its deal."""
    _mine(business, deal)
    for event in session.exec(select(DealEvent).where(DealEvent.deal_id == deal.id)).all():
        session.delete(event)
    session.flush()
    session.delete(deal)


# --- stages ---------------------------------------------------------------------------------------------


def _stage_name(name: str) -> str:
    name = _text(name, NAME_LIMIT)
    if not name:
        raise DealError("Назовите этап, например «Показ» или «Договор».")
    return name


def add_stage(session: Session, business: Business, name: str) -> DealStage:
    """A new open stage, the last before «won» and «lost»."""
    board_row = pipeline_of(session, business)
    rows = stages(session, board_row)
    if len(rows) >= MAX_STAGES:
        raise DealError(f"На доске уже {MAX_STAGES} этапов: объедините лишние, прежде чем добавлять.")
    stage = DealStage(business_id=business.id, pipeline_id=board_row.id, name=_stage_name(name), kind="open",
                      sort=max([s.sort for s in rows if s.kind == "open"], default=-1) + 1)
    session.add(stage)
    session.flush()
    return stage


def rename_stage(session: Session, business: Business, stage: DealStage, name: str) -> None:
    _mine(business, stage)
    stage.name = _stage_name(name)
    session.add(stage)


def shift_stage(session: Session, business: Business, stage: DealStage, step: int) -> bool:
    """One place left (-1) or right (+1) among the open stages; «won» and «lost» stay last. Returns whether it moved."""
    _mine(business, stage)
    if stage.kind != "open":
        return False
    board_row = session.get(DealPipeline, stage.pipeline_id)
    row = [s for s in stages(session, board_row) if s.kind == "open"]
    i = next(i for i, s in enumerate(row) if s.id == stage.id)
    j = i + (1 if step > 0 else -1)
    if not 0 <= j < len(row):
        return False
    row[i], row[j] = row[j], row[i]
    for n, s in enumerate(row):
        s.sort = n
        session.add(s)
    return True


def stage_counts(session: Session, business: Business) -> dict[int, int]:
    rows = session.exec(select(Deal.stage_id, func.count(Deal.id)).where(Deal.business_id == business.id).group_by(Deal.stage_id)).all()
    return {stage_id: n for stage_id, n in rows}


def delete_stage(session: Session, business: Business, stage: DealStage) -> None:
    _mine(business, stage)
    held = stage_counts(session, business).get(stage.id, 0)
    if held:
        raise DealError(f"В этапе «{stage.name}» сделок: {held}. Перенесите их в другой этап, потом удалите этап.")
    board_row = session.get(DealPipeline, stage.pipeline_id)
    same = [s for s in stages(session, board_row) if s.kind == stage.kind]
    if len(same) <= 1:
        word = {"open": "рабочий", "won": "«успешно»", "lost": "«отказ»"}[stage.kind]
        raise DealError(f"На доске нужен хотя бы один этап {word}: переименуйте этот вместо удаления.")
    session.delete(stage)
