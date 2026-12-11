"""Fixes from the independent review of #389–#396."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import billing, db, free_plan, stays
from joop.models import Business, Conversation, PanelUser, Staff
from joop.presets import create_business
from joop.web.accounts import add_login
from joop.web.app import create_app
from joop.web.saas import checklist, next_step

from .conftest import NOW_UTC
from .test_stays import TODAY
from .test_web import csrf_of, login


def _business(slug: str, niche: str) -> int:
    with db.new_session() as s:
        b = create_business(s, slug=slug, name=slug.title(), password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        return b.id


def _sign_in(c, slug: str) -> str:
    c.post("/login", data={"slug": slug, "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
    return csrf_of(c.get("/panel").text)


def test_a_login_is_tied_to_a_person_only_where_people_take_bookings(settings, rt, business):
    """A repair shop's «master» login opened an app with nothing but the price list: no bookings of her own anywhere."""
    repair = _business("remont", "repair")
    with TestClient(create_app(settings, rt, init=False)) as c:
        _sign_in(c, "remont")
        assert "Привязать к сотруднику" not in c.get("/panel/accounts").text
    with db.new_session() as s:
        b = s.get(Business, repair)
        person = s.exec(select(Staff).where(Staff.business_id == repair)).first()
        user, why = add_login(s, b, "Азамат", "azamat", "pass-12345678", str(person.id))
        assert why == "" and user.staff_id is None  # a staff login, not a master's
        s.rollback()
    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)  # the dental clinic: masters stay
        assert "Привязать к сотруднику из «Врачи»" in c.get("/panel/accounts").text


def test_the_leads_page_of_a_clinic_reads_whole(settings, rt, business):
    with TestClient(create_app(settings, rt, init=False)) as c:
        login(c)
        assert "(перезвоните и подтвердите время) и то, что ИИ передал людям" in c.get("/panel/leads").text


def test_a_car_hire_takes_no_return_on_a_closed_day_and_a_hotel_guest_may_leave_on_one(engine):
    hire = _business("prokat", "carrental")
    with db.new_session() as s:
        b = s.get(Business, hire)
        b.closed_dates = (TODAY + timedelta(days=12)).isoformat()
        s.add(b)
        conv = Conversation(business_id=hire, channel="telegram", chat_id="r1")
        s.add(conv)
        s.commit()
        car = s.exec(select(Staff).where(Staff.business_id == hire)).first()
        data = {"room_id": car.id, "check_in": (TODAY + timedelta(days=10)).isoformat(),
                "check_out": (TODAY + timedelta(days=12)).isoformat(), "guests": 1}
        out = stays.book(s, b, conv, data, "Забронировала.", TODAY, NOW_UTC, False, "telegram", "Алмаз", "+996555667788")
        assert out.stay is None and "мы не работаем" in out.reply  # the car would come back to a closed office
        assert stays.closed_on(b, TODAY + timedelta(days=10), TODAY + timedelta(days=12)) == [TODAY + timedelta(days=12)]
        b.niche = "hotel"
        assert stays.closed_on(b, TODAY + timedelta(days=10), TODAY + timedelta(days=12)) == []  # guests just leave


def test_the_next_step_button_says_business_cards_where_the_business_comes_to_the_customer(engine):
    for slug, niche, action in (("voda", "water", "Визитки с QR-кодом"), ("dent", "dental", "Табличка с QR-кодом")):
        bid = _business(slug, niche)
        with db.new_session() as s:
            items = checklist(s, s.get(Business, bid), NOW_UTC)
        for item in items:
            item["done"] = item["key"] != "real"
        assert next_step(items)["action"] == action, niche


def test_the_free_plan_speaks_of_the_business_s_own_section(settings, rt, engine):
    """A law firm on the free plan read «Для одного мастера… Второй мастер» and «один мастер» on «Запуск»."""
    bid = _business("yurist", "legal")
    with db.new_session() as s:
        for extra in s.exec(select(Staff).where(Staff.business_id == bid)).all()[1:]:
            extra.active = False
            s.add(extra)
        free_plan.switch(billing.start_trial(s, s.get(Business, bid), 14, NOW_UTC))
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        _sign_in(c, "yurist")
        page = c.get("/panel/billing").text
        assert "Пока в разделе «Специалисты» одна строка, без срока." in page and "мастер" not in page.lower()
        assert "Бесплатный тариф: одна строка в «Специалисты», без срока" in c.get("/panel/setup").text
    with db.new_session() as s:
        assert billing.state(billing.get_subscription(s, bid), NOW_UTC).label == "Бесплатный тариф"
        assert s.exec(select(PanelUser).where(PanelUser.business_id == bid)).all() == []
