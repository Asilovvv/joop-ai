"""«Другой бизнес» at sign-up: three answers say what the business does, and the panel shows only that.

Before, every business without a niche of its own got the panel of one that books for a time: «Записи», «Окна»
and «Мастера» for a shop that only sells goods.
"""

from sqlmodel import select

from joop import db
from joop.models import Business
from joop.niches import all_packs, get_pack, other_kind, picker_packs
from joop.web.app import nav_for

from .test_saas import app_client, csrf_of, saas_settings  # noqa: F401 (fixtures)


def test_three_answers_pick_the_variant_and_none_is_listed_as_a_niche():
    assert other_kind(True, False, False) == "other" and other_kind(False, False, False) == "other_requests"
    assert other_kind(False, True, False) == "other_goods" and other_kind(False, True, True) == "other_delivery"
    assert other_kind(True, True, False) == "other_mixed" and other_kind(True, True, True) == "other_mixed_delivery"
    for by_time in (True, False):
        for goods in (True, False):
            for delivery in (True, False):
                pack = get_pack(other_kind(by_time, goods, delivery))
                assert pack.has("booking") == by_time and pack.has("order") == goods, pack.name
                if goods:
                    assert ("delivery" in pack.order_modes) == delivery, pack.name
    listed = picker_packs()
    assert [k for k, p in listed.items() if p.label == "Другой бизнес"] == ["other"] and list(listed)[-1] == "other"
    assert len(all_packs()) - len(listed) == 5
    assert "other_goods" in picker_packs(keep="other_goods")  # its own settings page still shows what it is


def _signup(client, **answers):
    token = csrf_of(client.get("/signup").text)
    return client.post("/signup", data={"name": "Лавка", "niche": "other", "contact_name": "Бектур", "phone": "0555 123 456",
                                        "password": "long-password", "csrf": token, **answers}, follow_redirects=False)


def _keys(business):
    return {k for _, k, _ in nav_for(business)}


def test_a_shop_without_a_niche_gets_orders_and_no_slots(app_client):
    page = app_client.get("/signup").text
    assert 'name="other_time"' in page and 'name="other_goods"' in page and 'name="other_delivery"' in page
    assert _signup(app_client, other_asked="1", other_goods="1", other_delivery="1").headers["location"] == "/panel/setup"
    with db.new_session() as s:
        b = s.exec(select(Business)).one()
        assert b.niche == "other_delivery"
        assert "orders" in _keys(b) and not {"bookings", "slots", "staff"} & _keys(b)
    menu = app_client.get("/panel").text
    assert 'href="/panel/orders"' in menu and 'href="/panel/slots"' not in menu
    assert "Другой бизнес" in app_client.get("/panel/settings").text


def test_a_form_that_did_not_ask_signs_up_as_before(app_client):
    _signup(app_client)  # an old page or a script: no answers at all is not «нет» three times
    with db.new_session() as s:
        assert s.exec(select(Business)).one().niche == "other"


def test_the_app_signs_up_the_same_way(app_client):
    r = app_client.post("/api/mobile/signup", json={"name": "Цех", "niche": "other", "phone": "0555 100 300",
                                                    "password": "long-password", "other_time": False, "other_goods": False})
    assert r.status_code == 200
    with db.new_session() as s:
        assert s.exec(select(Business)).one().niche == "other_requests"
