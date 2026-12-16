"""Numbers agree with their words on the site, the panel and the level test, and the site claims nothing it has not
measured (a sweep of Joop's own site on 17 Dec): «44 сфер», «Отправить 1 клиентам», «1 визитов», «до 1 гостей»,
«21 вопросов», «На все 5 сообщения» — and «Доля сообщений в нерабочее время у наших пилотов — 25–40%», when no
pilot has started yet."""

import dataclasses

from fastapi.testclient import TestClient

from joop.lang import plural
from joop.web.app import create_app, templates

from .test_saas import saas_settings  # noqa: F401  (fixture)


def _render(source: str, **values) -> str:
    return templates.env.from_string(source).render(**values)


def test_the_site_claims_no_pilots_and_counts_its_spheres_in_russian(saas_settings, rt, engine):  # noqa: F811
    rt.settings = saas_settings
    with TestClient(create_app(saas_settings, rt, init=False)) as c:
        home = c.get("/").text
    assert "пилот" not in home  # no pilot has run yet: no figure of theirs on the page
    assert "30% в поле — пример, а не измерение" in home and 'href="/audit"' in home
    assert " сфер, у каждой" not in home and "сфер бизнеса" not in home  # 44: «сферы»
    for days, words in ((1, "1 день"), (3, "3 дня"), (14, "14 дней"), (21, "21 день")):
        page = TestClient(create_app(dataclasses.replace(saas_settings, trial_days=days), rt, init=False)).get("/signup").text
        assert f"{words} бесплатно" in page, (days, page[:200])


def test_each_number_takes_its_own_word():
    cases = {
        "Отправить {{ n }} {{ n|forms('клиенту', 'клиентам', 'клиентам') }}": {1: "Отправить 1 клиенту", 2: "Отправить 2 клиентам"},
        "{{ n }} {{ n|forms('визит', 'визита', 'визитов') }}": {1: "1 визит", 3: "3 визита", 11: "11 визитов", 21: "21 визит"},
        "до {{ n }} {{ n|forms('гостя', 'гостей', 'гостей') }}": {1: "до 1 гостя", 4: "до 4 гостей", 21: "до 21 гостя"},
    }
    for source, expected in cases.items():
        for n, text in expected.items():
            assert _render(source, n=n) == text
    assert plural(44, "сфера", "сферы", "сфер") == "сферы"


def test_the_panel_and_test_pages_use_the_forms():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "joop" / "web" / "templates"
    text = {name: (root / name).read_text(encoding="utf-8") for name in
            ("broadcasts.html", "cash.html", "stays.html", "test_start.html", "site_audit.html", "site_home.html")}
    assert "{{ pv.reachable }} клиентам" not in text["broadcasts.html"]
    assert "{{ m.visits }} визитов" not in text["cash.html"]
    assert "{{ r.capacity }} гостей" not in text["stays.html"]
    assert "{{ count }} вопросов" not in text["test_start.html"] and "{{ t.minutes }} минут" not in text["test_start.html"]
    assert "сообщения ответ пришёл бы" not in text["site_audit.html"] and "вопросов остались" not in text["site_audit.html"]
    assert "у наших пилотов" not in text["site_home.html"]
