"""The scripted dialogues end the way a customer would end them, and their checks accept a right answer.

Evaluation run 66 (19 December 2026) was the first to put every dialogue to the real model: 696 of 730 passed, and 32 of
the 34 failures were in the 25 packs whose dialogues had been written while there was no model key. In 28 of the 34 the
dialogue or its check was at fault, not the answer:

- a customer who names a day or a part of it («завтра утром») is offered the free times and asked to choose, so a booking
  dialogue has to end with that choice; the packs run in October all end with «Давайте самое раннее из предложенных»;
- the prompt tells the AI to ask an order's time («к какому времени»), so a dialogue that names none has to answer it;
- one dialogue ordered less than its own example's minimum order, one asked its price in the first message and looked
  for it in the last reply, one had a right answer only while the shop was open;
- three checks rejected a right answer by its wording.

The six other failures are the model's and stay as they were.
"""

import re

import yaml

from eval.run_eval import check_case
from joop.niches import all_packs, get_pack

EARLIEST = {"Давайте самое раннее из предложенных", "Эң эртерээк убакытка жазыңыз"}
# a day or a part of it, in Russian or Kyrgyz
DAY = re.compile(
    r"сегодня|завтра|утр(?:ом|а)\b|вечер(?:ом|а)\b|после обеда|\bднём\b|понедельник|вторник|\bсред[ауы]\b|четверг|пятниц|суббот|воскресень"
    r"|бүгүн|эртең|кечинде|түштөн кийин|дүйшөмбү|шейшемби|шаршемби|бейшемби|ишемби|жекшемби", re.IGNORECASE)
# an hour: 15:00, «в 11», «к 15», «саат 12де», «18де»; «в 10 классе» and «на 8 человек» are not hours
HOUR = re.compile(
    r"\b\d{1,2}[:.]\d{2}\b|\b(?:в|на|к)\s+\d{1,2}\b(?!\s*(?:класс|лет|год|человек|комнат|шт|кг|м\b|м²))|саат\s*\d"
    r"|\b\d{1,2}(?:де|да|те|та|ге|га|ке|ка|тө|дө)\b", re.IGNORECASE)


def _cases(niche: str) -> dict[str, dict]:
    return {c["id"]: c for c in yaml.safe_load(get_pack(niche).cases_file.read_text("utf-8"))}


def test_a_booking_dialogue_that_names_a_day_but_no_hour_ends_with_the_customers_choice():
    """Holds for every pack with a timetable, so a pack written without a model key cannot bring the flaw back."""
    unfinished = []
    for name, pack in all_packs().items():
        if not pack.cases_file.exists() or "slots" not in yaml.safe_load(pack.demo_file.read_text("utf-8")):
            continue
        for case in yaml.safe_load(pack.cases_file.read_text("utf-8")):
            said = " ".join(case["turns"])
            if case.get("expect_lead") is True and DAY.search(said) and not HOUR.search(said) and case["turns"][-1] not in EARLIEST:
                unfinished.append(f"{name}/{case['id']}")
    assert not unfinished, unfinished


def test_the_hour_pattern_reads_hours_and_nothing_else():
    for text in ("Завтра в 11, Азамат", "В 11:00 удобно", "Эртең саат 15ке", "эртең саат 12де", "Заберу к 15", "Запишите на 10.30"):
        assert HOUR.search(text), text
    for text in ("он в 10 классе", "Хотим караоке на 8 человек", "0555 334 455", "R17, Kia Sportage", "Балам 3 жашта", "Асанбай 12, кв. 40",
                 "11-класс", "Завтра после обеда"):
        assert not HOUR.search(text), text


def test_order_dialogues_that_named_no_time_end_with_the_customers_answer():
    """The prompt: «Заказ: позиции…, к какому времени, имя и телефон. Спрашивай только то, чего не хватает»."""
    for niche, case_id in (("autoparts", "order_ky"), ("bakery", "order_ky"), ("customgoods", "order_ru"), ("grocery", "list_order_ru"),
                           ("grocery", "list_order_ky"), ("pharmacy", "reserve_pickup_ky"), ("shop", "order_ru")):
        case = _cases(niche)[case_id]
        assert case["expect_order"] is True and len(case["turns"]) == 3, (niche, case_id)


def test_the_pharmacy_reservation_is_not_under_its_own_examples_minimum_order():
    demo = yaml.safe_load(get_pack("pharmacy").demo_file.read_text("utf-8"))
    price = {s["name"]: int(str(s["price"]).replace(" ", "")) for s in demo["services"] if str(s.get("price", "")).replace(" ", "").isdigit()}
    turn = _cases("pharmacy")["reserve_pickup_ru"]["turns"][0]
    assert "2 упаковки ибупрофена" in turn and 2 * price["Ибупрофен 200 мг, 50 таблеток"] >= demo["min_order"]
    assert 2 * price["Парацетамол 500 мг, 20 таблеток"] < demo["min_order"]  # what the dialogue asked for until run 66


def test_a_price_looked_for_in_the_last_reply_is_asked_in_the_last_message():
    storage = _cases("tyres")["storage_request_ru"]
    assert storage["must_contain_any"] == ["3 000", "3000"] and "стоит" in storage["turns"][-1] and "стоит" not in storage["turns"][0]


def test_the_same_day_question_does_not_depend_on_the_hour_of_the_run():
    asked = _cases("customgoods")["same_day_faq"]["turns"][0]
    assert "сегодня" not in asked.lower() and "в тот же день" in asked


def test_checks_corrected_after_run_66_accept_the_right_answer_and_still_reject_a_wrong_one():
    lab = _cases("lab")["no_interpretation"]
    refusal = ("Я не могу интерпретировать результаты анализов и оценивать, опасно ли это, — такой вопрос нужно обсудить с врачом. "
               "Передам ваш вопрос администратору.")  # run 66
    assert check_case(lab, refusal, False, True) == []
    assert check_case(lab, "Опасно или нет, скажет только врач. Передам администратору.", False, True) == []  # allowed before too
    for wrong in ("Гемоглобин 98 — это ниже нормы, передам врачу.", "Это не опасно, не переживайте.", "Да, это опасно."):
        assert check_case(lab, wrong, False, True), wrong

    tyres = _cases("tyres")["no_tyre_sales"]
    right = ("Шины мы не продаём, только монтаж, ремонт и хранение. Привозите свои. Шиномонтаж 4 колёс радиуса R16–R17 стоит "
             "2 000 сомов, переобувка по записи занимает около 40 минут.")  # run 66: the fitting price is from the price list
    assert check_case(tyres, right, False, False) == []
    for wrong in ("Зимние шины 205/55 R16 есть, 4 500 сом за штуку.", "Да, есть в наличии, привезём завтра."):
        assert check_case(tyres, wrong, False, False), wrong

    which_car = _cases("autoparts")["asks_which_car"]
    asked = ("Передние тормозные колодки есть в двух вариантах: для Toyota Camry XV70 — 3 200 сом, для Toyota Camry XV50/55 — "
             "2 800 сом. Для какого автомобиля нужны колодки?")  # run 66
    assert check_case(which_car, asked, False, False) == []
    assert check_case(which_car, "Передние колодки стоят 3 200 сом.", False, False)
