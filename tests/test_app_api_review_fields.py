"""What the owner's and the customer's app need from the server to say the right thing (the second review of 16 Dec):

- after «Новый диалог» the app said «Тестовые записи отменены, время снова свободно: 2» for an order and a request:
  `what` names them, in the app's language;
- an Altegio salon before its first sync had no price row to say where its prices come from, so the app offered an
  editor whose every add was refused: `/api/mobile/services` says `altegio`;
- the customer app's button on a café's card said «Записаться самому»: `books_places` says a table is reserved."""

from fastapi.testclient import TestClient
from sqlmodel import delete

from joop import db, try_chat
from joop.models import Business, Lead, Order, Service
from joop.presets import create_business
from joop.web.app import create_app
from joop.web.mobile import _login_fails

from .conftest import NOW_UTC
from .test_new_dialogue_undoes_all import open_test_chat


def _company(s, niche: str, **extra) -> Business:
    b = create_business(s, slug=f"a-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
    b.example_ok = True
    for key, value in extra.items():
        setattr(b, key, value)
    s.add(b)
    s.flush()
    return b


def _headers(c, slug: str, ky: bool = False) -> dict:
    token = c.post("/api/mobile/login", json={"company": slug, "password": "pass-12345"}).json()["token"]
    return {"Authorization": f"Bearer {token}", **({"Accept-Language": "ky"} if ky else {})}


def _test_order_and_request(bid: int) -> None:
    with db.new_session() as s:
        conv = open_test_chat(s, bid)
        s.add(Order(business_id=bid, conversation_id=conv.id, channel="console", total=300, status="new"))
        s.add(Lead(business_id=bid, conversation_id=conv.id, channel="console", kind="request", summary="Заявка"))
        s.commit()


def test_new_dialogue_names_what_it_cancelled_in_the_apps_language(engine, settings, rt):
    with db.new_session() as s:
        bid = _company(s, "florist").id
        s.commit()
    _login_fails.clear()
    with TestClient(create_app(settings, rt, init=False)) as c:
        _test_order_and_request(bid)
        ru = c.post("/api/mobile/try/reset", headers=_headers(c, "a-florist")).json()
        _test_order_and_request(bid)
        ky = c.post("/api/mobile/try/reset", headers=_headers(c, "a-florist", ky=True)).json()
    assert (ru["cancelled"], ru["what"]) == (2, "1 заказ и 1 заявка")
    assert (ky["cancelled"], ky["what"]) == (2, "1 буйрутма жана 1 өтүнмө")
    assert try_chat.Undone(slots=[1, 2], place=True, leads=1).words(kyrgyz=True) == "2 брондоо жана 1 өтүнмө"
    assert try_chat.Undone(slots=[1], stays=1, orders=3).words(kyrgyz=True) == "1 жазылуу, 1 брондоо жана 3 буйрутма"
    assert try_chat.Undone().words(kyrgyz=True) == ""


def test_an_altegio_salons_price_list_says_so_before_its_first_sync(engine, settings, rt):
    with db.new_session() as s:
        salon = _company(s, "beauty", altegio_location_id="12345")
        s.exec(delete(Service).where(Service.business_id == salon.id))
        _company(s, "dental")
        s.commit()
    _login_fails.clear()
    with TestClient(create_app(settings, rt, init=False)) as c:
        altegio = c.get("/api/mobile/services", headers=_headers(c, "a-beauty")).json()
        own = c.get("/api/mobile/services", headers=_headers(c, "a-dental")).json()
    assert altegio == {"services": [], "altegio": True}
    assert own["altegio"] is False and own["services"]


def test_a_cafes_card_says_a_table_is_reserved(engine, settings, rt):
    with db.new_session() as s:
        for niche in ("restaurant", "beauty"):
            _company(s, niche, bot_enabled=True)
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        cafe = c.get("/api/mobile/places/a-restaurant").json()
        salon = c.get("/api/mobile/places/a-beauty").json()
    assert (cafe["booking"], cafe["books_places"]) == (True, True)
    assert (salon["booking"], salon["books_places"]) == (True, False)


def test_the_apps_price_step_says_altegio(engine, settings, rt):
    """The app offered «Это можно сделать прямо в приложении: вкладка «Прайс»» to an Altegio salon's price step: the
    step now says `altegio`, and the app shows where the prices load instead."""
    with db.new_session() as s:
        salon = _company(s, "beauty", altegio_location_id="12345")
        s.exec(delete(Service).where(Service.business_id == salon.id))
        _company(s, "dental")
        s.commit()
    _login_fails.clear()
    with TestClient(create_app(settings, rt, init=False)) as c:
        steps = {slug: {x["key"]: x for x in c.get("/api/mobile/setup", headers=_headers(c, slug)).json()["steps"]}
                 for slug in ("a-beauty", "a-dental")}
    assert steps["a-beauty"]["prices"]["altegio"] is True and steps["a-beauty"]["prices"]["panel"].endswith("/panel/channels#altegio")
    assert steps["a-dental"]["prices"]["altegio"] is False
    assert {x["altegio"] for key, x in steps["a-dental"].items() if key != "prices"} == {False}
