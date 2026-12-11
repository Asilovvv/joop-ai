"""Taxi and transfers (joop/niches/taxi): the code finds the route, the airport included, in the tariffs and says
it in a ride's words; a trip is a request the dispatcher confirms."""

import pytest
from fastapi.testclient import TestClient

from joop import db, routes
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Business, Lead
from joop.niches import _load, get_pack, picker_packs
from joop.presets import create_business
from joop.web.app import MORE, create_app, nav_for, nav_groups, nav_more
from joop.web.menu import action_label, people_title

from .conftest import NOW_UTC, FakeLLM
from .test_web import csrf_of


def service():
    with db.new_session() as s:
        b = create_business(s, slug="taxi", name="Такси", password="taxi-pass-123", niche="taxi", demo=True, now_utc=NOW_UTC)
        b.example_ok = True  # its tariffs are its own (they equal the example)
        s.commit()
        return b


def say(business_id, text, llm, ext, chat="t1"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage("telegram", chat, "text", text, "", ext), lambda: llm, NOW_UTC)
        s.commit()
        return out


def test_the_pack_takes_trips_as_requests_and_prices_routes_by_code():
    pack = get_pack("taxi")
    assert picker_packs()["taxi"].label == "Такси и трансферы"
    assert pack.outcomes == {"lead", "handoff"} and pack.offers("route_price") and pack.route_words == "passengers"
    assert pack.lead_label == "Заявка на поездку" and "дата и время подачи" in pack.lead_fields
    assert action_label(pack, "ru") == "Оставить заявку" and people_title(pack, "ky") == "Айдоочулар"
    assert get_pack("cargo").route_words == "" and routes.WORDS[""] is routes.CARGO_WORDS  # cargo reads as before


def test_the_airport_is_a_place_and_a_name_is_not():
    assert routes.route_in("Сколько стоит из аэропорта Манас в Бишкек?") == ("Аэропорт Манас", "Бишкек")
    assert routes.route_in("Бишкектен аэропортко канча?") == ("Бишкек", "Аэропорт Манас")
    assert routes.places_in("Меня зовут Манас, нужна машина") == []
    assert routes.route_of("Аэропорт Манас — Бишкек, минивэн") == frozenset({"Аэропорт Манас", "Бишкек"})


def test_another_citys_airport_is_that_city_not_manas():
    """Independent review of 9 Dec: «аэропорт» alone was always Manas, so «из аэропорта Алматы в Бишкек» got the
    Manas–Bishkek tariff as checked by the system."""
    assert routes.route_in("Сколько стоит трансфер из аэропорта Алматы в Бишкек?") == ("Алматы", "Бишкек")
    assert routes.route_in("Из аэропорта Ош до Бишкека") == ("Ош", "Бишкек")
    assert routes.route_in("Из аэропорта г. Ош в Джалал-Абад") == ("Ош", "Джалал-Абад")
    assert routes.route_in("Алматы аэропорттон Бишкекке канча?") == ("Алматы", "Бишкек")
    assert routes.route_in("Из ташкентского аэропорта в Бишкек") is None  # a city we do not know: no route, no price
    # Bishkek's own airport is Manas, by any name
    assert routes.route_in("Из аэропорта в Бишкек") == ("Аэропорт Манас", "Бишкек")
    assert routes.route_in("Из бишкекского аэропорта в Каракол") == ("Аэропорт Манас", "Каракол")


def test_almaty_airport_gets_the_almaty_tariff(engine):
    b = service()
    llm = FakeLLM([AgentReply("8 000 сом седан.")])
    say(b.id, "Сколько стоит трансфер из аэропорта Алматы в Бишкек?", llm, "t1")
    system = llm.calls[0]["system"]
    assert "Маршрут Алматы — Бишкек найден в прайсе (проверено системой):" in system
    assert "Аэропорт Манас — Бишкек найден" not in system


def test_the_route_hint_speaks_of_a_ride(engine):
    b = service()
    llm = FakeLLM([AgentReply("1 200 сом седан, 2 000 минивэн."), AgentReply("Талас уточнит диспетчер."), AgentReply("Откуда и куда?")])
    say(b.id, "Нас шестеро, из аэропорта в Бишкек, сколько?", llm, "t1")
    say(b.id, "А из Бишкека до Таласа?", llm, "t2", chat="t2")
    say(b.id, "Ош, Нарын, Каракол", llm, "t3", chat="t3")
    found, missing, many = (call["system"] for call in llm.calls)
    assert "Маршрут Аэропорт Манас — Бишкек найден в прайсе (проверено системой):" in found
    assert "- Аэропорт Манас — Бишкек, седан: 1 200 (до 3 пассажиров, встреча с табличкой)" in found
    assert "- Аэропорт Манас — Бишкек, минивэн: 2 000 (до 6 пассажиров)" in found
    assert ("Называй только эти цены; если поездка не подходит под строку прайса (другой адрес, больше пассажиров или "
            "багажа), окончательную цену подтверждает диспетчер.") in found and "груз" not in found.split("Маршрут")[1]
    assert "Маршрута Бишкек — Талас нет в прайсе (проверено системой)." in missing and "диспетчер рассчитает" in missing
    assert "Уточни, откуда и куда ехать; цену пока не называй." in many


def test_a_trip_is_a_request_with_its_answers(engine):
    b = service()
    llm = FakeLLM([AgentReply("Записала заявку, диспетчер подтвердит машину.", lead={
        "name": "Айдана", "phone": "0555343435", "details": "мкр Джал 12 → аэропорт, завтра 06:00, 2 пассажира, 2 чемодана"})])
    out = say(b.id, "Завтра в 6 в аэропорт, двое. Айдана, 0555 343 435", llm, "t1")
    with db.new_session() as s:
        lead = s.get(Lead, out.qualified_lead_id)
        assert lead.summary.startswith("Заявка на поездку") and "2 чемодана" in lead.details
    system = llm.calls[0]["system"]
    assert "не обещай, что машина приедет к определённой минуте" in system and "откуда (адрес подачи), куда" in system


def test_route_words_are_checked(tmp_path, monkeypatch):
    import joop.niches as niches

    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "pack.yaml").write_text("label: X\nwho: x\noutcomes: [lead]\nroute_words: boats\n", encoding="utf-8")
    monkeypatch.setattr(niches, "PACKS_DIR", tmp_path)
    with pytest.raises(ValueError, match="route_words"):
        _load("x")


def test_a_new_service_gets_requests_and_tariffs_and_no_booking_screens(settings, rt, engine):
    b = service()
    keys = {k for _, k, _ in nav_for(b)}
    groups = dict(nav_groups(nav_for(b), nav_more(b)))
    main = {k for title, entries in groups.items() if title != MORE for _, k, _ in entries}
    assert {"leads", "services"} <= main and not {"bookings", "orders", "slots", "stays", "jobs", "staff"} & keys
    assert "stock" not in main  # under «Ещё», as for every business that sells no goods
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert 'value="taxi"' in c.get("/signup").text
        c.post("/login", data={"slug": "taxi", "password": "taxi-pass-123", "csrf": csrf_of(c.get("/login").text)})
        assert "<h1>Тарифы</h1>" in c.get("/panel/services").text and "Аэропорт Манас — Бишкек, седан" in c.get("/panel/services").text
        c.post("/panel/menu", data={"enabled": "1", "chat_url": "", "csrf": csrf_of(c.get("/panel/menu").text)})
        page = c.get("/m/taxi").text
        assert ">Оставить заявку</a>" in page and 'class="qty"' not in page
        assert "цены, сроки, заявка.</div>" in c.get("/c/taxi").text
