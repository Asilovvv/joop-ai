"""A business that takes orders and books no visits (water delivery) could not reach the reminder to repeat an
order: its switch lives on /panel/followups, and the menu showed that page only to businesses with bookings. The
switch is off by default, so the reminders never went out unless the owner typed the address by hand.
"""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import Business, Service
from joop.presets import create_business
from joop.web.app import MORE, REPEAT_ORDERS, create_app, nav_for, nav_groups, nav_more

from .conftest import NOW_UTC
from .test_web import csrf_of


def _business(slug, niche):
    with db.new_session() as s:
        b = create_business(s, slug=slug, name=slug, password=f"{slug}-pass-123", niche=niche, demo=True, now_utc=NOW_UTC)
        s.commit()
        return b


def _login(c, slug):
    c.post("/login", data={"slug": slug, "password": f"{slug}-pass-123", "csrf": csrf_of(c.get("/login").text)})


def _menu(b):
    groups = dict(nav_groups(nav_for(b), nav_more(b)))
    return ({label for title, items in groups.items() if title != MORE for _, key, label in items if key == "followups"},
            {label for _, key, label in groups.get(MORE, []) if key == "followups"})


def test_the_menu_leads_to_the_reminders_where_orders_repeat(engine):
    assert _menu(_business("suu", "water")) == ({REPEAT_ORDERS}, set())  # in sight: it is how its customers come back
    assert _menu(_business("salon", "beauty")) == (set(), {"Отзывы и возврат"})  # as before
    assert _menu(_business("dukon", "shop")) == (set(), set())  # orders that do not repeat: nothing to set up


def test_the_page_of_a_water_delivery_is_about_orders_only_and_saves_the_switch(settings, rt, engine):
    b = _business("suu", "water")
    with db.new_session() as s:
        row = s.get(Business, b.id)
        row.loyalty_every, row.loyalty_reward, row.intake_questions = 5, "скидка 10%", "Этаж?"  # set while it was another niche
        s.add(row)
        s.commit()
        bottle = s.exec(select(Service).where(Service.business_id == b.id, Service.name == "Вода питьевая, бутыль 19 л")).one()
    with TestClient(create_app(settings, rt, init=False)) as c:
        _login(c, "suu")
        page = c.get("/panel/followups").text
        assert "<h1>Повторные заказы</h1>" in page and '<a href="/panel/followups" class="on" aria-current="page">' in page
        assert "Напоминать клиентам повторить заказ" in page and f'name="repeat_{bottle.id}"' in page
        for visit_only in ("Оценка после визита", "Вопросы перед визитом", "Бонус за повторные визиты", "Последние оценки", "средняя оценка"):
            assert visit_only not in page, visit_only
        assert "напоминаний за месяц — они выключены" in page and "только в течение суток после последнего сообщения клиента" in page
        c.post("/panel/followups", data={"return_invites": "1", f"repeat_{bottle.id}": "10", "csrf": csrf_of(page)})
        assert "они выключены" not in c.get("/panel/followups").text
    with db.new_session() as s:
        row = s.get(Business, b.id)
        assert row.return_invites and s.get(Service, bottle.id).repeat_days == 10
        assert (row.loyalty_every, row.loyalty_reward, row.intake_questions) == (5, "скидка 10%", "Этаж?")  # not wiped by a form without them


def test_a_salon_keeps_the_whole_page(settings, rt, engine):
    _business("salon", "beauty")
    with TestClient(create_app(settings, rt, init=False)) as c:
        _login(c, "salon")
        page = c.get("/panel/followups").text
        assert "<h1>Отзывы и возврат клиентов</h1>" in page
        for part in ("Оценка после визита", "Пригласить снова", "Вопросы перед визитом", "Бонус за повторные визиты", "Последние оценки"):
            assert part in page, part
        c.post("/panel/followups", data={"review_requests": "1", "loyalty_every": "5", "loyalty_reward": "скидка 10%", "csrf": csrf_of(page)})
    with db.new_session() as s:
        row = s.exec(select(Business).where(Business.slug == "salon")).one()
        assert row.review_requests and (row.loyalty_every, row.loyalty_reward) == (5, "скидка 10%") and not row.return_invites
