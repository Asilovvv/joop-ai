"""The launch checklist's price step of a salon whose price list comes from Altegio.

Found by the independent review of 16 Dec (#437): the step told such a salon «Цена изменилась — поменяйте её здесь, и
ИИ сразу ответит по-новому» — but the next sync with Altegio puts Altegio's price back; and with the sign-up example
still listed (switched off by the sync) it said «замените цены и названия на свои», though a row typed in Joop is
switched off by the next sync too, so the step could never be done."""

from sqlmodel import select

from joop import altegio, checklist_ky, db
from joop.models import Business, Service
from joop.niches import get_pack
from joop.presets import create_business
from joop.timeutil import utc_to_local
from joop.web.saas import checklist

from .conftest import NOW_UTC
from .test_altegio import LOC, FakeAltegio, make_client

ALTEGIO = "Прайс приходит из Altegio: услуги и цены меняйте там — Joop подхватит изменения сам."


def step(bid: int, kyrgyz: bool = False) -> dict:
    with db.new_session() as s:
        b = s.get(Business, bid)
        steps = checklist(s, b, NOW_UTC)
        if kyrgyz:
            steps = checklist_ky.kyrgyz(steps, b, get_pack(b.niche))
        return next(x for x in steps if x["key"] == "prices")


def test_a_salon_on_altegio_is_told_where_its_prices_live(engine):
    with db.new_session() as s:  # a sign-up: the sphere's example in the price list, then Altegio connected
        b = create_business(s, slug="salon", name="Салон", password="pass-12345", niche="dental", demo=True, now_utc=NOW_UTC)
        b.altegio_location_id = LOC
        s.add(b)
        s.commit()
        bid, tz = b.id, b.timezone
    with db.new_session() as s:
        altegio.sync(s, s.get(Business, bid), make_client(FakeAltegio(utc_to_local(NOW_UTC, tz))), NOW_UTC)
        s.commit()
        synced = len(s.exec(select(Service).where(Service.business_id == bid, Service.external_id != "")).all())
        switched_off = len(s.exec(select(Service).where(Service.business_id == bid, Service.external_id == "",
                                                        Service.available == False)).all())  # noqa: E712
    assert synced > 0 and switched_off > 0  # Altegio's prices; the example is still there, switched off
    ru, ky = step(bid), step(bid, kyrgyz=True)
    assert ru["done"] and ru["hint"] == ALTEGIO and ru["title"].endswith(f": {synced}")
    assert "пример" not in ru["title"] and "поменяйте её здесь" not in ru["hint"]
    assert "Altegio" in ky["hint"] and "мисал" not in ky["title"]
