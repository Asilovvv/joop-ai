"""Independent review of 8 Dec 2026 on #370, #373, #378: the panel side."""

import inspect
import re

from sqlmodel import select

from joop import db
from joop.models import Business
from joop.web import saas

from .test_web import client, login  # noqa: F401 - the client fixture


def _set(slug: str, **fields) -> None:
    with db.new_session() as s:
        b = s.exec(select(Business).where(Business.slug == slug)).one()
        for k, v in fields.items():
            setattr(b, k, v)
        s.add(b)
        s.commit()


def test_the_dashboards_next_step_button_leads_somewhere(client, business):
    """The Telegram step's link is «#telegram», the token form on /panel/setup; the dashboard copied it and had no
    such form (finding 2)."""
    token = login(client)
    _set("aktish", address="Бишкек, Киевская 1", phone="+996 555 111 222", telegram_bot_token="")
    client.post("/panel/try", data={"csrf": token, "text": "Сколько стоит чистка?"})  # the «try» step is done
    card = re.search(r'<section class="card launch" id="launch">(.*?)</section>', client.get("/panel").text, re.S).group(1)
    assert "Подключите Telegram-бота" in card
    assert re.search(r'<a class="btn small" href="/panel/setup#telegram"', card)
    assert "ниже" not in card and "на странице «Запуск»" in card
    assert 'href="#telegram"' in client.get("/panel/setup").text  # there the anchor is right


def test_the_test_chat_does_not_answer_on_the_event_loop():
    """Finding 1 (high): try_send became async and called the model on the event loop, so one owner's test message
    froze every webhook and panel for the length of the model call."""
    assert "run_in_threadpool" in inspect.getsource(saas.try_send)


def test_a_file_named_text_is_not_sent_to_the_model_as_its_repr(client, business):
    token = login(client)
    r = client.post("/panel/try", files={"text": ("x.txt", b"file body")}, data={"csrf": token}, follow_redirects=True)
    assert "UploadFile(" not in r.text


def test_example_chips_may_wrap_and_tables_wrap_on_a_laptop():
    css = open("joop/web/static/app.css", encoding="utf-8").read()
    assert re.search(r"\.try-examples \.chip \{[^}]*white-space: normal", css)
    nowrap = [m.start() for m in re.finditer(r"\.scroll \.table th, \.scroll \.table td \{ white-space: nowrap; \}", css)]
    assert len(nowrap) == 1 and "@media (max-width: 600px)" in css[nowrap[0] - 120:nowrap[0]]  # phones only


# --- #381: a price by wheel radius -----------------------------------------------------------------------------

def test_a_price_by_wheel_radius_gets_som_after_the_price_not_inside_the_radius():
    """Finding 5: «R13–R15 1 600» showed as «R13 сом–R15 1 600» on the public page and in the app."""
    from joop.web.menu import price_label
    for price in ("R13–R15 1 600, R16–R17 2 000, R18–R20 2 600", "R13–R15 200, R16–R17 250, R18–R20 300"):
        for lang in ("ru", "ky"):
            label = price_label(price, lang)
            assert "R13 сом" not in label and "R13 с" not in label, label
    assert price_label("205/55 R16 — 4 500", "ru") == "205/55 R16 — 4 500 сом"
    assert price_label("1 кг — 450", "ru") == "1 кг — 450 сом"  # quantities still are


def test_the_tyres_showcase_page_shows_no_som_inside_a_radius(engine, settings, rt):
    from fastapi.testclient import TestClient

    from joop.presets import create_business, showcase
    from joop.web.app import create_app

    from .conftest import NOW_UTC
    with db.new_session() as s:
        b = create_business(s, slug="shina", name="Шиномонтаж", password="shina-pass-123", niche="tyres", demo=True, now_utc=NOW_UTC)
        showcase(s, b)
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        page = c.get("/m/shina").text
        assert "R16–R17 2 000" in page and "R13 сом" not in page
