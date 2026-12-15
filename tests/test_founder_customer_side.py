"""The founder console shows every company from three sides in one row: the founder's own numbers, «Открыть панель»
(the owner's side) and «Глазами клиента» (the customer's side: the company's page and its chat). Before, the
customer's side had no link: the founder typed /m/<login> by hand to see what a company's customers see."""

import re

from joop import db
from joop.presets import create_business

from .conftest import NOW_UTC
from .test_saas import app_client, owner_login, saas_settings  # noqa: F401  (fixtures)


def company(slug: str, name: str, page: bool, ai_on: bool) -> None:
    with db.new_session() as s:
        b = create_business(s, slug=slug, name=name, password="pass-12345", niche="dental", demo=True, now_utc=NOW_UTC)
        b.example_ok, b.menu_enabled, b.bot_enabled = True, page, ai_on
        s.add(b)
        s.commit()


def row(html: str, name: str) -> str:
    start = html.index(f"<b>{name}</b>")
    return html[start:html.index("</td>", start)]


def test_the_founder_opens_what_a_company_s_customers_see(app_client):
    company("with-page", "Дент С Страницей", page=True, ai_on=True)
    company("chat-only", "Дент Без Страницы", page=False, ai_on=True)
    company("ai-off", "Дент Выключен", page=False, ai_on=False)
    owner_login(app_client)
    home = app_client.get("/owner").text
    both = row(home, "Дент С Страницей")
    assert "Глазами клиента:" in both
    assert re.findall(r'<a href="(/[mc]/[a-z-]+)" target="_blank" rel="noopener">([а-я]+)</a>', both) == [
        ("/m/with-page", "страница"), ("/c/with-page", "чат")]
    # a link is offered only when there is something behind it
    chat_only = row(home, "Дент Без Страницы")
    assert "/m/chat-only" not in chat_only and '<a href="/c/chat-only"' in chat_only
    assert "Глазами клиента" not in row(home, "Дент Выключен")
    assert app_client.get("/m/with-page").status_code == 200 and app_client.get("/c/with-page").status_code == 200
    assert app_client.get("/c/chat-only").status_code == 200
    assert app_client.get("/m/chat-only").status_code == 404 and app_client.get("/c/ai-off").status_code == 404
    # and the page says what a message written there is
    assert "компания получит его как сообщение клиента" in home
