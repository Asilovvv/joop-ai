"""The public page's description — what a link preview in Telegram or WhatsApp shows — says what the AI does here.

Found on the demo server's example hotel: its page /m/<login>, shared in a chat, previewed as «Отвечает
ИИ-администратор — в любое время, записывает в свободное окно». Every shop, hotel and taxi with a channel said that
in its description, though nothing is booked there; the page itself showed the line only where a time is booked."""

import re

import pytest
from fastapi.testclient import TestClient

from joop import db
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC


def description(settings, rt, niche: str, lang: str = "") -> str:
    with db.new_session() as s:
        b = create_business(s, slug=f"p-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok, b.menu_enabled = True, True  # its page is on; the chat on the site is its channel
        s.add(b)
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        html = c.get(f"/m/p-{niche}" + (f"?lang={lang}" if lang else "")).text
    return re.search(r'<meta name="description" content="([^"]*)"', html).group(1)


@pytest.mark.parametrize("niche,does", [
    ("dental", "записывает в свободное окно"),
    ("restaurant", "сам оформляет бронь"),
    ("hotel", "бронирует свободные даты"),
    ("customgoods", "принимает заказы"),
    ("shop", "принимает заказы"),
    ("taxi", "принимает заявки"),
])
def test_the_description_says_what_the_ai_does_here(niche, does, engine, settings, rt):
    text = description(settings, rt, niche)
    assert f"Отвечает ИИ-администратор — в любое время, {does}." in text, text
    if niche not in ("dental",):
        assert "запис" not in text


@pytest.mark.parametrize("niche,does", [("hotel", "бош күндөрдү брондойт"), ("shop", "буйрутма кабыл алат"),
                                        ("taxi", "өтүнмө кабыл алат"), ("dental", "бош убакытка жазат")])
def test_and_in_kyrgyz(niche, does, engine, settings, rt):
    assert does in description(settings, rt, niche, "ky")
