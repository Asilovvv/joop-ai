"""Sewing workshops and made-to-measure tailoring (joop/niches/sewing): a fitting is a booking, a batch is a
request with the answers a technologist needs, and a receipt answers «готово ли».
"""

from fastapi.testclient import TestClient

from joop import db
from joop.niches import get_pack, picker_packs
from joop.presets import create_business
from joop.web.app import create_app, nav_for, nav_groups, nav_more
from joop.web.menu import action_label

from .conftest import NOW_UTC
from .test_web import csrf_of


def test_the_pack_books_fittings_takes_batch_requests_and_keeps_receipts():
    pack = get_pack("sewing")
    assert picker_packs()["sewing"].label == "Швейный цех и пошив на заказ"
    assert all(pack.has(o) for o in ("booking", "request", "lead", "handoff")) and not pack.has("order")
    assert pack.offers("jobs") and pack.job_words["item_label"] == "Что шьём"
    assert pack.lead_label == "Заявка на пошив партии" and "количество" in pack.lead_fields
    assert action_label(pack, "ru") == "Записаться"  # the page's main button: a fitting


def test_a_new_workshop_gets_its_panel_and_the_example(settings, rt, engine):
    with db.new_session() as s:
        b = create_business(s, slug="ceh", name="Цех", password="ceh-pass-12", niche="sewing", demo=True, now_utc=NOW_UTC)
        s.commit()
        groups = dict(nav_groups(nav_for(b), nav_more(b)))
        main = {k for t, items in groups.items() if t != "Ещё" for _, k, _ in items}
        assert {"bookings", "jobs", "leads", "slots", "staff", "services"} <= main and "orders" not in main
        assert "stock" not in main  # a workshop sells no goods from a shelf
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "ceh", "password": "ceh-pass-12", "csrf": csrf_of(c.get("/login").text)})
        jobs = c.get("/panel/jobs").text
        assert "Принимаете заказ на пошив" in jobs and "30418" in jobs and "Платье вечернее" in jobs
        prices = c.get("/panel/services").text
        assert "Школьная форма" in prices and "Пошив партии: футболки" in prices
