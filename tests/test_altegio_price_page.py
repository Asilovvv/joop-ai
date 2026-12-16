"""A salon on Altegio: the price step's twins agree with it (second independent review of 16 Dec, about #445).

The step said «Прайс приходит из Altegio», but the page it links to told the owner to replace and add prices; the panel
saved price edits that the next sync reverted (the app refuses them); before the first sync the dashboard offered
«Заменить пример на свои цены»; and services removed in Altegio were still counted («Прайс: 2» while the AI offers 1)."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import altegio, db
from joop.models import Business, Service
from joop.presets import create_business
from joop.timeutil import utc_to_local
from joop.web.app import _login_fails, create_app
from joop.web.saas import checklist, next_step

from .conftest import NOW_UTC
from .test_altegio import LOC, FakeAltegio, make_client
from .test_web import csrf_of


def _salon(sync: bool = True) -> tuple[int, FakeAltegio]:
    with db.new_session() as s:
        b = create_business(s, slug="salon", name="Салон", password="pass-12345", niche="beauty", demo=True, now_utc=NOW_UTC)
        b.altegio_location_id = LOC
        s.add(b)
        s.commit()
        bid, tz = b.id, b.timezone
    fake = FakeAltegio(utc_to_local(NOW_UTC, tz))
    if sync:
        with db.new_session() as s:
            altegio.sync(s, s.get(Business, bid), make_client(fake), NOW_UTC)
            s.commit()
    return bid, fake


def _step(bid: int) -> dict:
    with db.new_session() as s:
        return next(x for x in checklist(s, s.get(Business, bid), NOW_UTC) if x["key"] == "prices")


def test_the_page_says_where_prices_live_and_takes_only_kyrgyz_names(engine, settings, rt):
    bid, _ = _salon()
    with db.new_session() as s:
        row = s.exec(select(Service).where(Service.business_id == bid, Service.external_id != "")).first()
        rid, price = row.id, row.price
    _login_fails.clear()
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "salon", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
        page = c.get("/panel/services").text
        assert "Прайс приходит из Altegio" in page and "ИИ называет клиентам только эти цены" not in page
        assert "Исправьте на свои" not in page and 'id="add"' not in page and "Заполнить из текста" not in page
        token = csrf_of(page)
        saved = c.post(f"/panel/services/{rid}", data={"name": "Новая", "name_ky": "Жаңы", "price": "999", "available": "1",
                                                        "csrf": token}).text
        assert "Кыргызское название сохранено" in saved
        added = c.post("/panel/services", data={"name": "Своя услуга", "price": "500", "csrf": token}).text
        assert "Прайс берётся из Altegio: добавьте услугу там" in added
        assert "Прайс берётся из Altegio: снимите услугу там" in c.post(f"/panel/services/{rid}/delete", data={"csrf": token}).text
    with db.new_session() as s:
        row = s.get(Service, rid)
        assert (row.name_ky, row.price) == ("Жаңы", price) and row.name != "Новая"
        assert s.exec(select(Service).where(Service.business_id == bid, Service.name == "Своя услуга")).first() is None


def test_the_step_counts_what_altegio_offers_and_points_to_the_first_sync(engine):
    bid, fake = _salon(sync=False)
    step = _step(bid)
    assert step["count"] == 0 and step["href"] == "/panel/channels#altegio" and "ещё не загружен" in step["hint"]
    assert next_step([step])["action"] == "Загрузить прайс из Altegio"
    with db.new_session() as s:
        altegio.sync(s, s.get(Business, bid), make_client(fake), NOW_UTC)
        s.commit()
    assert _step(bid)["count"] == 2 and _step(bid)["href"] == "/panel/services"
    fake.services = fake.services[:1]  # one of the two removed in Altegio
    with db.new_session() as s:
        altegio.sync(s, s.get(Business, bid), make_client(fake), NOW_UTC)
        s.commit()
    assert _step(bid)["count"] == 1 and _step(bid)["title"].endswith(": 1")
