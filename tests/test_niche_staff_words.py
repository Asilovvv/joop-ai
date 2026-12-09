"""Panel pages name the people the niche has: a law firm's «Специалисты», a clinic's «Врачи» — not a salon's «мастер»."""

from fastapi.testclient import TestClient

from joop import db
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of


def _pages(settings, rt, niche: str, paths: list[str]) -> dict[str, str]:
    with db.new_session() as s:
        create_business(s, slug=niche, name=niche.title(), password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": niche, "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
        return {p: c.get(p).text for p in paths}


def test_a_law_firm_reads_its_own_word_for_its_people(settings, rt, engine):
    pages = _pages(settings, rt, "legal", ["/panel/cash", "/panel/gaps", "/panel/accounts", "/panel/channels", "/panel/setup"])
    assert "После визита сотрудник отмечает" in pages["/panel/cash"] and "по разделу «Специалисты»" in pages["/panel/cash"]
    assert "Привязать к сотруднику из «Специалисты»" in pages["/panel/accounts"]
    assert "Табличка с QR-кодом на стойке" in pages["/panel/setup"] and 'href="/panel/card"' in pages["/panel/setup"]
    for path, page in pages.items():
        assert "мастер" not in page.split("<main")[-1].lower(), path


def test_a_water_delivery_gets_its_qr_on_business_cards(settings, rt, engine):
    page = _pages(settings, rt, "water", ["/panel/setup"])["/panel/setup"]
    assert "Наклейка с QR-кодом на машине и визитке" in page and 'href="/panel/cards"' in page
