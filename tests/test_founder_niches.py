"""The founder's companies by sphere on /owner: «столько кафе, столько стоматологий», who pays, what the AI brought."""

import re

from sqlmodel import select

from joop import db
from joop.models import Business, Lead
from joop.presets import create_business

from .conftest import NOW_UTC
from .test_saas import app_client, owner_login, saas_settings, signup  # noqa: F401  (fixtures)


def cells(html: str, label: str) -> list[str]:
    row = re.search(rf"<tr[^>]*>\s*<td><a href=\"/owner\?niche=\w+#companies\">{re.escape(label)}</a></td>(.*?)</tr>", html, re.S)
    assert row, f"no row for {label}"
    return [re.sub(r"\s+", " ", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row.group(1), re.S)]


def test_the_founder_sees_companies_by_sphere_and_opens_one(app_client):
    assert signup(app_client, name="Ак-Тиш Дент", niche="dental", phone="0555 123 456").headers["location"] == "/panel/setup"
    app_client.cookies.clear()  # another owner, another browser
    assert signup(app_client, name="Дент Плюс", niche="dental", phone="0555 123 457").headers["location"] == "/panel/setup"
    app_client.cookies.clear()
    with db.new_session() as s:
        create_business(s, slug="cafe", name="Кафе Навои", password="cafe-pass-1", niche="restaurant", now_utc=NOW_UTC)
        paid = s.exec(select(Business).where(Business.name == "Ак-Тиш Дент")).one()
        s.add(Lead(business_id=paid.id, kind="request", summary="Заявка на запись: чистка", created_at=NOW_UTC))
        s.commit()
        paid_id = paid.id
    csrf = owner_login(app_client)
    app_client.post(f"/owner/business/{paid_id}", data={"action": "paid", "csrf": csrf})
    home = app_client.get("/owner").text
    assert "Компании по сферам (3)" in home and "Компании (3)" in home
    # sphere · companies · paying · on trial · messages / results in 30 days
    assert cells(home, "Стоматологии") == ["2", "1", "1", "0 / 1"]
    assert cells(home, "Кафе и рестораны")[:3] == ["1", "0", "0"]
    assert home.index(">Стоматологии</a>") < home.index(">Кафе и рестораны</a>")  # the largest sphere first
    one = app_client.get("/owner?niche=restaurant").text
    assert "Кафе и рестораны: компаний 1" in one and "показать все 3" in one and '<tr class="on">' in one
    assert "<b>Кафе Навои</b>" in one and "<b>Дент Плюс</b>" not in one
    assert "Компании по сферам (3)" in one and cells(one, "Стоматологии")[0] == "2"  # the table still counts everyone
    assert "Компании (3)" in app_client.get("/owner?niche=no-such").text  # an unknown sphere shows all
