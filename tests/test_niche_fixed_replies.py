"""Fixed replies the code sends in the model's place speak of what the niche does (review of 9 Dec, findings 2 and 3).

A taxi passenger asked for a name was told «Чтобы записать вас», and every new business greeted /start with
«что беспокоит или на какую услугу хотите записаться» — a clinic's words, sent to taxis, groceries and yurt camps.
"""

import pytest

from joop import db
from joop.agent.engine import (
    ASK_CONTACTS_REPLIES,
    ASK_CONTACTS_REPLY,
    DEFAULT_GREETING,
    default_greeting,
    handle_incoming,
)
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Business
from joop.niches import all_packs
from joop.presets import create_business

from .conftest import NOW_UTC, FakeLLM

BOOKING_WORDS = ("запис", "беспокоит")
NO_CONTACTS = {"name": "", "phone": ""}


def make(niche: str) -> int:
    with db.new_session() as s:
        b = create_business(s, slug=f"n{niche}".replace("_", ""), name="Тест", password="secret-pass", niche=niche,
                            now_utc=NOW_UTC)
        b.greeting = ""  # as after sign-up: the default greeting is what customers get
        s.commit()
        return b.id


def say(business_id: int, text: str, llm) -> str:
    kind = "command" if text.startswith("/") else "text"
    with db.new_session() as s:
        b = s.get(Business, business_id)
        out = handle_incoming(s, b, IncomingMessage("telegram", "77", kind, text, "Гость", f"t:{text}"),
                              lambda: llm, NOW_UTC)
        s.commit()
        return out.reply or ""


@pytest.mark.parametrize("niche", sorted(all_packs()))
def test_start_greeting_fits_every_niche(engine, niche):
    pack = all_packs()[niche]
    greeting = default_greeting(pack).format(name="Тест")
    assert "ИИ-помощник" in greeting  # the first contact on Telegram still says it is an AI (joop/trust.py)
    if not pack.has("booking"):
        assert not any(w in greeting.lower() for w in BOOKING_WORDS), (niche, greeting)
    assert say(make(niche), "/start", FakeLLM([])).startswith(greeting)


@pytest.mark.parametrize("niche,action", [
    (n, a) for n, p in sorted(all_packs().items())
    for a in ("lead", "stay", "request") if p.has(a) and not p.has("booking")
])
def test_asking_for_contacts_never_promises_an_appointment_where_there_is_none(engine, niche, action):
    data = dict(NO_CONTACTS)
    if action == "request":
        reply = AgentReply("Хорошо!", booking={**data, "slot_id": None, "service": "", "preferred_time": "завтра"})
    elif action == "stay":
        reply = AgentReply("Хорошо!", stay={**data, "check_in": "", "check_out": "", "guests": 2})
    else:
        reply = AgentReply("Хорошо!", lead={**data, "details": "завтра в 6:00 в аэропорт"})
    answer = say(make(niche), "Нужно на завтра", FakeLLM([reply]))
    assert answer in ASK_CONTACTS_REPLIES, (niche, answer)
    assert "записать" not in answer, (niche, answer)


def test_booking_niches_keep_their_words(business):
    assert ASK_CONTACTS_REPLY in ASK_CONTACTS_REPLIES and "записать" in ASK_CONTACTS_REPLY
    assert default_greeting(all_packs()["dental"]) == DEFAULT_GREETING
