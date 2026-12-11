"""«Разбор недели»: dialogues in which the AI answered and the customer left with nothing, for the owner to read.

Podium's AI performance review (release 26.10) hands owners a weekly set of conversations to read and give feedback
on. Here the set is chosen by code, with no model: the last 7 days' real dialogues where the AI answered, the customer
went quiet for at least a few hours and nothing came of it — no booking, order, stay or request, and nothing handed
to people (those are on the same page already, as questions without an answer: joop/faq_gaps.py). The owner reads
each one and either writes how the AI should have answered, which becomes an entry of «Вопросы» so the next customer
gets that answer, or marks the dialogue as fine. Either way it leaves the list (Conversation.ai_checked_at).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlmodel import Session, select

from .broadcasts import OPT_IN_REPLY, OPT_IN_REPLY_KY, OPT_OUT_REPLY, OPT_OUT_REPLY_KY, START, STOP_AFTER_BROADCAST, STOP_ALWAYS, _norm
from .lang import is_kyrgyz_message
from .models import Booking, Business, Conversation, Faq, Lead, Message, Order, Stay
from .stats import real_conversation
from .timeutil import utc_to_local

WINDOW = timedelta(days=7)
QUIET = timedelta(hours=3)  # the customer has not written for this long: the dialogue is over, not in progress
SHOWN = 5
SCANNED = 60  # newest dialogues looked at
LINES = 6  # the last messages shown of each dialogue
MIN_LETTERS = 4  # «ок» or a rating is not a question

_LETTER = re.compile(r"[^\W\d_]")
# «стоп» to a broadcast and the reply to it are a subscription change, not a question the AI answered
_OPT_WORDS = STOP_ALWAYS | STOP_AFTER_BROADCAST | START
_OPT_REPLIES = {OPT_IN_REPLY, OPT_IN_REPLY_KY, OPT_OUT_REPLY, OPT_OUT_REPLY_KY}
# what the customer left without, in the words of the outcomes this niche has (a bakery has no «запись»)
_LEFT_WITHOUT = (("booking", "записи"), ("stay", "брони"), ("order", "заказа"), ("lead", "заявки"), ("request", "заявки"))


def left_without(pack) -> str:
    """«без записи или заявки», «без заказа или заявки», …: only what this business's customers can come away with."""
    words: list[str] = []
    for outcome, word in _LEFT_WITHOUT:
        if pack.has(outcome) and word not in words:
            words.append(word)
    if not words:
        return "без результата"
    return "без " + (words[0] if len(words) == 1 else ", ".join(words[:-1]) + " или " + words[-1])


def _opt_exchange(m: Message) -> bool:
    text = (m.text or "").strip()
    return (m.role == "customer" and _norm(text) in _OPT_WORDS) or (m.role == "ai" and text in _OPT_REPLIES)


@dataclass
class Item:
    conversation_id: int
    at: datetime  # local time of the business: the AI's last reply
    channel: str
    customer: str  # the name the customer gave or the messenger showed, or ""
    question: str  # the customer's question: the last message with «?», else the first one
    lines: list[tuple[str, str]]  # (customer | ai, text) of the last messages, oldest first
    kyrgyz: bool


def _no_result(session: Session, conv_id: int) -> bool:
    """Nothing came of the dialogue: no booking, order, stay, request or anything handed to people."""
    for model in (Booking, Order, Stay, Lead):
        if session.exec(select(model.id).where(model.conversation_id == conv_id).limit(1)).first() is not None:
            return False
    return True


def pending(session: Session, business: Business, now_utc: datetime) -> list[Item]:
    """Up to SHOWN dialogues of the last week to read, newest first."""
    from .agent.engine import ERROR_REPLY  # a reply the model failed to give is an outage, not an answer to judge

    convs = session.exec(
        select(Conversation).where(
            Conversation.business_id == business.id, real_conversation(), Conversation.ai_checked_at.is_(None),  # type: ignore[union-attr]
            Conversation.blocked_at.is_(None),  # type: ignore[union-attr]
            Conversation.last_message_at >= now_utc - WINDOW, Conversation.last_message_at <= now_utc - QUIET,
        ).order_by(Conversation.last_message_at.desc(), Conversation.id.desc()).limit(SCANNED)
    ).all()
    items: list[Item] = []
    for conv in convs:
        rows = session.exec(select(Message).where(Message.conversation_id == conv.id)
                            .order_by(Message.created_at, Message.id)).all()
        if not rows or rows[-1].role != "ai" or rows[-1].text == ERROR_REPLY:
            continue  # the customer wrote last (someone owes an answer) or the model failed
        if any(m.role == "staff" for m in rows):
            continue  # a person took the dialogue over: not the AI's answer to judge
        rows = [m for m in rows if not _opt_exchange(m)]
        asked = [m for m in rows if m.role == "customer" and len(_LETTER.findall(m.text or "")) >= MIN_LETTERS]
        # this week's dialogue: the customer wrote this week. A broadcast, a reminder or an invitation the business
        # sent to an old chat moves last_message_at, but there is no new question in it for the AI to have lost.
        if not asked or asked[-1].created_at < now_utc - WINDOW or not _no_result(session, conv.id):
            continue
        # the question the customer came with: the last one asked («…?»), not «подумаю» at the end; else the first message
        questions = [m for m in asked if "?" in m.text]
        question = (questions[-1] if questions else asked[0]).text.strip()
        shown = [(m.role, (m.text or "").strip()[:500]) for m in rows if m.role in ("customer", "ai") and (m.text or "").strip()]
        items.append(Item(conv.id, utc_to_local(rows[-1].created_at, business.timezone), conv.channel,
                          (conv.customer_name or conv.display_name or "").strip(), question[:300], shown[-LINES:], is_kyrgyz_message(question)))
        if len(items) >= SHOWN:
            break
    return items


def check(session: Session, business: Business, conversation_id: int, now_utc: datetime, question: str = "",
          answer: str = "", question_ky: str = "") -> bool:
    """The owner read the dialogue: with an answer, it becomes an entry of «Вопросы» (the question in Russian, as the
    FAQ form takes it, with the customer's Kyrgyz wording beside it, and the answer the AI should have given);
    without, the dialogue was fine. False for a dialogue that is not this business's."""
    conv = session.get(Conversation, conversation_id)
    if conv is None or conv.business_id != business.id:
        return False
    question, answer = " ".join(question.split())[:300], answer.strip()[:2000]
    if question and answer:
        session.add(Faq(business_id=business.id, question=question, question_ky=" ".join(question_ky.split())[:300],
                        answer=answer))
    conv.ai_checked_at = now_utc
    session.add(conv)
    return True
