"""The launch checklist's price step says what is true of this business's prices.

Found walking the demo server's example companies: their prices are shown to customers as their own (example_ok),
yet the step said «Мы добавили пример… Настоящим клиентам ИИ его не называет: замените цены». Every owner who had
replaced the sign-up example with their own prices read the same, and so did the app, in Kyrgyz."""

from sqlmodel import delete, select

from joop import checklist_ky, db
from joop.models import Business, Service
from joop.niches import get_pack
from joop.web.saas import checklist

from .conftest import NOW_UTC
from .test_saas import app_client, saas_settings, signup  # noqa: F401  (fixtures)

EXAMPLE = "Мы добавили пример, чтобы тестовый чат отвечал сразу."
EXAMPLE_KY = "Тесттик чат дароо жооп бериши үчүн мисал коштук."


def step(business_id: int, kyrgyz: bool = False) -> dict:
    with db.new_session() as s:
        b = s.get(Business, business_id)
        steps = checklist(s, b, NOW_UTC)
        if kyrgyz:
            steps = checklist_ky.kyrgyz(steps, b, get_pack(b.niche))
        return next(x for x in steps if x["key"] == "prices")


def test_the_price_step_follows_the_prices(app_client):
    signup(app_client)  # a sign-up gets the sphere's example prices
    with db.new_session() as s:
        bid = s.exec(select(Business.id)).one()
    fresh, fresh_ky = step(bid), step(bid, kyrgyz=True)
    assert EXAMPLE in fresh["hint"] and "не называет" in fresh["hint"] and not fresh["done"]
    assert EXAMPLE_KY in fresh_ky["hint"]
    # the owner says «Это наши настоящие данные»: the prices are theirs, customers see them
    with db.new_session() as s:
        b = s.get(Business, bid)
        b.example_ok = True
        s.add(b)
        s.commit()
    own, own_ky = step(bid), step(bid, kyrgyz=True)
    assert own["done"] and EXAMPLE not in own["hint"] and "не называет" not in own["hint"]
    assert own["hint"] == "ИИ называет клиентам цены только отсюда. Цена изменилась — поменяйте её здесь, и ИИ сразу ответит по-новому."
    assert EXAMPLE_KY not in own_ky["hint"] and "айтпайт" not in own_ky["hint"]
    # no prices at all
    with db.new_session() as s:
        s.exec(delete(Service).where(Service.business_id == bid))
        s.commit()
    empty, empty_ky = step(bid), step(bid, kyrgyz=True)
    assert not empty["done"] and empty["hint"].startswith("ИИ называет клиентам цены только отсюда: добавьте свои")
    assert EXAMPLE_KY not in empty_ky["hint"]
    # the panel's launch page shows the same
    page = app_client.get("/panel/setup").text
    assert "ИИ называет клиентам цены только отсюда: добавьте свои" in page and EXAMPLE not in page
