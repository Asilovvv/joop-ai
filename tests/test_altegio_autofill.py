"""A salon whose price list comes from Altegio adds no typed prices through «Заполнить из текста» (the second review
of 16 Dec, after #462). #462 refused adding a service on «Прайс», but the same form on «Вопросы» still added the
text's prices: the AI offered such a row to customers until the next sync switched it off, up to 10 minutes later.
The app's Kyrgyz launch step had no «not loaded yet» version either."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import checklist_ky, db
from joop.models import Business, Faq, Service
from joop.niches import get_pack
from joop.web import autofill as page
from joop.web.app import create_app
from joop.web.saas import checklist

from .conftest import NOW_UTC
from .test_autofill import ANSWER, SOURCE, Writer
from .test_web import csrf_of, login


@pytest.fixture
def web(settings, rt, business):
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.altegio_location_id = "12345"
        s.add(b)
        s.commit()
    page.reset_limits()
    with TestClient(create_app(settings, rt, init=False)) as c:
        yield c
    page.reset_limits()


def _services(business_id: int) -> set[str]:
    with db.new_session() as s:
        return set(s.exec(select(Service.name).where(Service.business_id == business_id)).all())


def test_the_text_adds_answers_but_no_prices_to_an_altegio_salon(web, business, rt):
    rt._llm = Writer(json.dumps(ANSWER, ensure_ascii=False))
    token = login(web)
    before = _services(business.id)
    html = web.post("/panel/autofill", data={"csrf": token, "source": SOURCE, "back": "faq"}).text
    assert "Проверьте, что нашёл ИИ" in html and 'name="f0_q"' in html
    assert 'name="s0_name"' not in html and "Маникюр с покрытием" not in html
    assert "Прайс берётся из Altegio, поэтому цены из текста не добавляются" in html
    # a form posted with price rows anyway (an old page, by hand): the answers are added, the prices are not
    form = {"csrf": csrf_of(html), "back": "faq", "s0_on": "1", "s0_name": "Ламинирование бровей", "s0_price": "1 200",
            "f0_on": "1", "f0_q": "Какой график работы?", "f0_a": "Ежедневно с 9:00 до 21:00."}
    r = web.post("/panel/autofill/save", data=form)
    assert "Добавлено вопросов: 1." in r.text and "Добавлено: услуг" not in r.text
    assert _services(business.id) == before
    with db.new_session() as s:
        assert s.exec(select(Faq).where(Faq.question == "Какой график работы?")).one().answer == "Ежедневно с 9:00 до 21:00."
    only_prices = {"csrf": csrf_of(r.text), "back": "faq", "s0_on": "1", "s0_name": "Ламинирование бровей", "s0_price": "1 200"}
    assert "Прайс берётся из Altegio: добавьте услуги там" in web.post("/panel/autofill/save", data=only_prices).text
    assert _services(business.id) == before


def test_a_text_of_prices_only_is_sent_back_with_where_prices_live(web, business, rt):
    rt._llm = Writer(json.dumps({"services": ANSWER["services"][:2], "faq": []}, ensure_ascii=False))
    token = login(web)
    before = _services(business.id)
    r = web.post("/panel/autofill", data={"csrf": token, "source": SOURCE, "back": "services"})
    assert "Прайс берётся из Altegio: добавьте услуги там — Joop подхватит изменения сам." in r.text
    assert "Проверьте, что нашёл ИИ" not in r.text and _services(business.id) == before


def test_the_kyrgyz_price_step_of_an_altegio_salon_before_its_first_sync(engine, business):
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.altegio_location_id = "12345"
        for row in s.exec(select(Service).where(Service.business_id == b.id)).all():
            s.delete(row)
        s.add(b)
        s.commit()

    def step() -> tuple[dict, dict]:
        with db.new_session() as s:
            b = s.get(Business, business.id)
            ru = next(x for x in checklist(s, b, NOW_UTC) if x["key"] == "prices")
            ky = next(x for x in checklist_ky.kyrgyz(checklist(s, b, NOW_UTC), b, get_pack(b.niche)) if x["key"] == "prices")
            return ru, ky

    ru, ky = step()
    assert "ещё не загружен" in ru["hint"]
    assert "жүктөлө элек" in ky["hint"] and "«Обновить сейчас»" in ky["hint"] and "өзгөртүңүз" not in ky["hint"]
    with db.new_session() as s:  # the first sync brought the prices
        s.add(Service(business_id=business.id, name="Стрижка", price="500", external_id="77"))
        s.commit()
    ru, ky = step()
    assert "услуги и цены меняйте там" in ru["hint"] and "ошол жерден өзгөртүңүз" in ky["hint"]
