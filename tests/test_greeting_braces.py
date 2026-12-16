"""The owner's own /start greeting may hold braces: only «{name}» is the company's name. `str.format` read every
brace as a placeholder, so «Пишите {имя} и телефон» raised KeyError and /start answered nothing (found while
reviewing #466 and #471 on 16 Dec)."""

from joop import db
from joop.agent.engine import handle_incoming
from joop.channels.base import IncomingMessage
from joop.models import Business
from joop.presets import create_business

from .conftest import NOW_UTC


def _start(bid: int, greeting: str, chat: str) -> str:
    with db.new_session() as s:
        b = s.get(Business, bid)
        b.greeting = greeting
        s.add(b)
        s.commit()
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, bid), IncomingMessage("telegram", chat, "command", "/start", "А", f"g{chat}"),
                              lambda: None, NOW_UTC)
        s.commit()
        return out.reply


def test_a_greeting_with_braces_of_its_own_answers_start(engine):
    with db.new_session() as s:
        bid = create_business(s, slug="braces", name="Айгерим", password="pass-12345", niche="beauty", demo=True,
                              now_utc=NOW_UTC).id
        s.commit()
    assert _start(bid, "Здравствуйте! Пишите {имя} и телефон — «{name}» на связи.", "1") == \
        "Здравствуйте! Пишите {имя} и телефон — «Айгерим» на связи."
    assert _start(bid, "Скидка {до 20%} всю неделю }{ {0}", "2").startswith("Скидка {до 20%} всю неделю }{ {0}")
    assert "«Айгерим»" in _start(bid, "", "3")  # the standard greeting keeps the company's name
