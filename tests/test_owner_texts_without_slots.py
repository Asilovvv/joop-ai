"""Independent review of 11 Dec (PR #401), findings 4 and 5: in niches where nobody books a time, the daily digest
counted one request the AI qualified twice («заявок через ИИ 1, заявок администратору 1»), and the owner's Telegram
commands still spoke of bookings and free windows («записей на сегодня нет», /gaps with «0 из 0»)."""

from datetime import timedelta

import pytest

from joop import db, owner_commands
from joop.agent.llm import AgentReply
from joop.models import Business
from joop.niches import all_packs
from joop.scheduler import digest_text

from .conftest import NOW_UTC
from .test_review_fixes_30 import make, say

NO_SLOTS = sorted(name for name, pack in all_packs().items() if not pack.has("booking"))
SLOTS = sorted(name for name, pack in all_packs().items() if pack.has("booking"))


def test_a_qualified_request_is_counted_once_in_the_digest(engine):
    taxi = make("taxi", "taxi")
    say(taxi, "Завтра в 6 в аэропорт. Айдана, 0555 343 435",
        AgentReply("Записала заявку.", lead={"name": "Айдана", "phone": "0555343435", "details": "мкр Джал → аэропорт, 06:00"}))
    with db.new_session() as s:
        text = digest_text(s, s.get(Business, taxi), NOW_UTC + timedelta(hours=1))
    assert "заявок через ИИ 1, заявок администратору 0." in text


@pytest.mark.parametrize("niche", NO_SLOTS)
def test_commands_without_bookings_speak_of_no_bookings(engine, niche):
    bid = make(niche.replace("_", "-"), niche)
    with db.new_session() as s:
        b = s.get(Business, bid)
        help_, today, gaps = (owner_commands.answer(s, b, c, NOW_UTC) for c in ("/help", "/today", "/gaps"))
    assert "/gaps" not in help_ and "запис" not in help_ and "окна" not in help_
    assert "запис" not in today
    assert gaps == owner_commands.NO_SLOTS and "0 из 0" not in gaps


@pytest.mark.parametrize("niche", SLOTS[:3])
def test_commands_with_bookings_are_unchanged(engine, niche):
    bid = make(niche.replace("_", "-"), niche)
    with db.new_session() as s:
        b = s.get(Business, bid)
        assert owner_commands.answer(s, b, "/help", NOW_UTC) == owner_commands.HELP
        assert owner_commands.answer(s, b, "/gaps", NOW_UTC).startswith("Свободных окон на 7 дней:")


def test_there_are_niches_on_both_sides():
    assert len(NO_SLOTS) >= 5 and len(SLOTS) >= 5
