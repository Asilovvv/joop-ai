"""Tyre services (joop/niches/tyres): prices by wheel radius, storage by request, a post in 15 minutes."""

from joop.niches import get_pack, picker_packs

from .test_carwash import prompt, soon_slot
from .test_web import client  # noqa: F401 - the client fixture


def test_the_pack():
    p = get_pack("tyres")
    assert p.label == "Шиномонтаж и хранение шин" and p.outcomes == {"booking", "request", "handoff"}
    assert p.lead_minutes == 15 and any("радиус" in r for r in p.rules) and any("хранение" in r.lower() for r in p.rules)
    assert "tyres" in picker_packs()


def test_sign_up_offers_it(client):
    assert 'value="tyres"' in client.get("/signup").text


def test_a_post_is_free_in_fifteen_minutes(engine):
    """«Можно сейчас?»: a post 20 minutes from now reaches the AI's list of times (lead_minutes 15), as a car
    wash's box does; a beauty salon would hide it for an hour."""
    b, slot = soon_slot("tyres", "shina-demo-tyres", minutes=20)
    assert slot.start.strftime("%H:%M") in prompt(b.id, "Пробил колесо, можно сейчас?")
