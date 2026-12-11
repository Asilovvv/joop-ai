"""Independent review of 11 Dec (PR #399): when the newest message gives no route, the route hint fell back to an
older message and stated that route's price as checked. «А из манасского аэропорта в Бишкек?» after «из Бишкека в
Каракол» got the Karakol price; «Караколдон аэропортко» read as Karakol's airport. Now an older route speaks for the
newest message only when that message names no place outside it, and a Kyrgyz «from»/«to» ending keeps a city apart
from the airport word."""

import pytest

from joop import routes
from joop.agent.llm import AgentReply

from .conftest import FakeLLM
from .test_taxi import say, service


@pytest.mark.parametrize("text, route", [
    ("А из манасского аэропорта в Бишкек сколько?", ("Аэропорт Манас", "Бишкек")),
    ("Из манасского аэропорта в Каракол", ("Аэропорт Манас", "Каракол")),
    ("Аэропорттон Караколго канча?", ("Аэропорт Манас", "Каракол")),
    ("Караколдон аэропортко канча?", ("Каракол", "Аэропорт Манас")),
    ("Аэропорттон Ошко канча?", ("Аэропорт Манас", "Ош")),
    # unchanged: another city's airport by its bare name or Russian genitive
    ("Алматы аэропорттон Бишкекке канча?", ("Алматы", "Бишкек")),
    ("Из аэропорта Ош до Бишкека", ("Ош", "Бишкек")),
    ("Бишкектен аэропортко канча?", ("Бишкек", "Аэропорт Манас")),
])
def test_the_airport_and_kyrgyz_endings(text, route):
    assert routes.route_in(text) == route


def _hint_after(first, second):
    b = service()
    say(b.id, first, FakeLLM([AgentReply("Цена по прайсу.")]), "f1")
    llm = FakeLLM([AgentReply("Уточните, пожалуйста, маршрут.")])
    say(b.id, second, llm, "f2")
    return llm.calls[0]["system"]


@pytest.mark.parametrize("first, second, stale", [
    ("Сколько из Бишкека в Каракол?", "А из ташкентского аэропорта в Бишкек?", "Бишкек — Каракол"),
    ("Сколько из аэропорта в Бишкек?", "А из ташкентского аэропорта в Бишкек?", "Аэропорт Манас — Бишкек"),
    ("Сколько из Бишкека в Каракол?", "А в Ош сколько?", "Бишкек — Каракол"),
    ("Бишкектен Алматыга канча?", "Нарын аэропорт канча?", "Бишкек — Алматы"),
    ("Сколько из Бишкека в Каракол?", "А из аэропорта?", "Бишкек — Каракол"),
])
def test_a_new_place_does_not_borrow_the_old_routes_price(engine, first, second, stale):
    system = _hint_after(first, second)
    assert f"Маршрут {stale} найден" not in system
    assert "Маршрут в последнем сообщении не ясен (проверено системой)." in system
    assert "цену пока не называй и прошлую цену не повторяй" in system


@pytest.mark.parametrize("second", ["А на минивэне сколько?", "А обратно, из Каракола в Бишкек?", "Нас трое, в Каракол"])
def test_a_follow_up_on_the_same_trip_keeps_its_route(engine, second):
    system = _hint_after("Сколько из Бишкека в Каракол?", second)
    assert "найден в прайсе (проверено системой)" in system and "Бишкек — Каракол" in system
    assert "не ясен" not in system
