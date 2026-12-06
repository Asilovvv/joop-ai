"""Contradictions in what the AI is told (joop/conflicts.py; weekly review of 4 Dec 2026, Podium AI Studio Insights)."""

from sqlmodel import select

from joop import db
from joop.conflicts import find
from joop.models import Business, Faq, Service

from .test_web import client, login  # noqa: F401 - the client fixture


def _set(business_id: int, **fields) -> None:
    with db.new_session() as s:
        b = s.get(Business, business_id)
        for k, v in fields.items():
            setattr(b, k, v)
        s.add(b)
        s.commit()


def _found(business_id: int) -> list[str]:
    with db.new_session() as s:
        return [c.text for c in find(s, s.get(Business, business_id))]


def test_the_clinic_as_signed_up_has_none(business):
    assert _found(business.id) == []


def test_hours_text_against_working_hours(business):
    _set(business.id, hours_text="Пн–Сб 10:00–20:00, воскресенье — выходной")
    found = _found(business.id)
    assert len(found) == 1 and "с 10:00 до 20:00" in found[0] and "с 09:00 до 19:00" in found[0]
    _set(business.id, hours_text="Пн–Пт 9:00–19:00, Сб 10:00–15:00, вс выходной")  # a shorter Saturday is no conflict
    assert _found(business.id) == []


def test_days_off_both_ways(business):
    _set(business.id, hours_text="Пн–Сб 09:00–19:00, вс и пн — выходные", days_off="7")
    assert _found(business.id) == ["В тексте часов «Пн–Сб 09:00–19:00, вс и пн — выходные» Пн — выходной, "
                                   "а в настройках этот день рабочий."]
    _set(business.id, hours_text="Без выходных, 09:00–19:00")
    assert any("без выходных, а выходные отмечены: Вс" in x for x in _found(business.id))


def test_an_answer_with_another_price(business):
    with db.new_session() as s:
        service = s.exec(select(Service).where(Service.business_id == business.id, Service.price_value != None)).first()  # noqa: E711
        s.add(Faq(business_id=business.id, question="Сколько стоит?",
                  answer=f"{service.name} у нас стоит {service.price_value + 500} сом. Запишитесь!"))
        s.add(Faq(business_id=business.id, question="А со скидкой?",
                  answer=f"{service.name} — {service.price_value} сом, скидок нет."))  # the same sum: fine
        s.commit()
        name = service.name
    found = _found(business.id)
    assert len(found) == 1 and found[0].startswith(f"В ответе на «Сколько стоит?» {name} — ")


def test_one_question_answered_twice(business):
    with db.new_session() as s:
        s.add(Faq(business_id=business.id, question="Есть парковка?", answer="Да, у входа."))
        s.add(Faq(business_id=business.id, question="есть  парковка", answer="Нет, парковки нет."))
        s.commit()
    assert _found(business.id) == ["На вопрос «есть  парковка» записаны два разных ответа. Оставьте один."]


def test_the_setup_page_shows_them(client, business):
    _set(business.id, hours_text="Ежедневно 10:00–20:00")
    login(client)
    page = client.get("/panel/setup").text
    assert "ИИ получает противоречивые сведения: 2" in page
    _set(business.id, hours_text="Пн–Сб 09:00–19:00, воскресенье — выходной")
    assert "противоречивые сведения" not in client.get("/panel/setup").text


def test_example_rows_are_not_checked(engine):
    from datetime import datetime

    from joop.signup import create_business
    with db.new_session() as s:
        b = create_business(s, slug="newclinic", name="Новая", password="secret-pass-1", niche="dental", demo=True,
                            now_utc=datetime(2026, 11, 4, 17))
        b.days_off = ""  # the hours text is still the example's: customers do not hear it, nothing to compare
        s.add(b)
        s.commit()
        assert find(s, b) == []


def test_the_app_gets_them_in_its_language(settings, rt, business):
    from fastapi.testclient import TestClient

    from joop.web.app import create_app

    from .test_mobile import auth, sign_in
    _set(business.id, hours_text="Ежедневно 10:00–20:00")
    with TestClient(create_app(settings, rt, init=False)) as c:
        headers = auth(sign_in(c).json()["token"])
        found = c.get("/api/mobile/setup", headers=headers).json()["conflicts"]
        assert len(found) == 2 and found[0]["panel"].endswith("/panel/settings")
        assert found[1]["text"].startswith("В тексте часов «Ежедневно 10:00–20:00» — без выходных")
        ky = c.get("/api/mobile/setup", headers={**headers, "Accept-Language": "ky"}).json()["conflicts"]
        assert ky[1]["text"].startswith("Саат текстинде «Ежедневно 10:00–20:00» — дем алышсыз")
