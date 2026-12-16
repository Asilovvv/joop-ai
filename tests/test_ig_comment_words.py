"""The keywords that turn an Instagram comment into a Direct message follow the sphere (sweep of 16 Dec).

With the owner's field empty every business used a salon's list («запись», «записаться», «окно»): «Хочу заказать
букет на завтра» under a flower shop's post, «Хотим забронировать номер» under a hotel's or «Столик на субботу» under
a café's got no answer unless it held a «?». The field's example on «Каналы» showed the salon's words too.

The independent review of 16 Dec found the first fix too narrow: a sphere's list replaced the salon's base, so a
hotel lost «Коттеджге жазылгым келет» and a tour operator «Запишите на конную прогулку» (the first messages of their
own evaluation dialogues), and the new stems answered thanks for past orders («Заказала, спасибо!»)."""

import dataclasses

from fastapi.testclient import TestClient

from joop import db, ig_comments
from joop.models import Business
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of


def _b(niche: str) -> Business:
    return Business(slug="x", name="X", niche=niche, ig_comments=True)


def test_a_salon_keeps_its_list_and_every_sphere_hears_its_own_customers():
    assert ig_comments.default_keywords("beauty") == ig_comments.DEFAULT_KEYWORDS
    florist, hotel, cafe, repair, salon = (_b(n) for n in ("florist", "hotel", "restaurant", "repair", "beauty"))
    assert ig_comments.wanted(florist, "Хочу заказать букет на завтра") and ig_comments.wanted(florist, "доставка есть")
    assert not ig_comments.wanted(salon, "Хочу заказать букет на завтра")  # a salon's list is as it was
    assert ig_comments.wanted(hotel, "Хотим забронировать номер на выходные")
    assert ig_comments.wanted(cafe, "Столик на субботу на четверых") and ig_comments.wanted(cafe, "заказать доставку")
    assert ig_comments.wanted(repair, "Нужна заявка на ремонт стиральной машины")
    for b in (florist, hotel, cafe, repair, salon):
        assert ig_comments.wanted(b, "Канча турат") and ig_comments.wanted(b, "цена") and not ig_comments.wanted(b, "Красота!")
        b.ig_comment_keywords = "акция"  # the owner's own words still replace the list
        assert ig_comments.wanted(b, "акция ещё идёт") and not ig_comments.wanted(b, "цена")


def test_the_channels_page_shows_the_spheres_list_as_the_example(engine, settings, rt):
    with db.new_session() as s:
        create_business(s, slug="kw-florist", name="Тест", password="pass-12345", niche="florist", demo=True, now_utc=NOW_UTC)
        s.commit()
    rt.settings = dataclasses.replace(settings, meta_verify_token="v", meta_app_secret="s")
    with TestClient(create_app(rt.settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "kw-florist", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
        page = c.get("/panel/channels").text
    assert f'placeholder="{ig_comments.default_keywords("florist")}"' in page and "заказать, доставка" in page


LOST = {  # sphere -> comments without «?» answered with the salon's list (the first five from the spheres' cases.yaml)
    "hotel": ["Коттеджге жазылгым келет", "Бөлмөгө жазылгым келет"],
    "yurts": ["Эки кишилик боз үйгө 2-августтан 4-августка чейин жазылгым келет", "Боз үйгө жазылсак болобу"],
    "leisure": ["Квестке жазылгым келет, 4 кишибиз", "Запишите нас на квест в субботу, нас 5", "Хотим записаться на квест"],
    "tours": ["Ысык-Көлгө 3 күндүк турга жазылгым келет", "Запишите на конную прогулку в субботу, я Денис",
              "Хочу записаться на тур в Каракол"],
    "events": ["Хочу записаться на консультацию по тою"],
    "bakery": ["Заказываю торт на субботу"],  # present tense: an order, not thanks
}
THANKS = {  # what the customer already did: nothing to answer in Direct
    "florist": ["Заказала, спасибо!", "Заказала у вас букет на 8 марта — очень красивый!"],
    "bakery": ["Заказывали торт на день рождения, все в восторге"],
    "hotel": ["Бронировали у вас номер в августе, всё понравилось"],
    "leisure": ["Бронировали караоке на пятницу, отлично посидели"],
    "shop": ["Оплатила наличными курьеру, всё пришло"],
    "taxi": ["Заказывали трансфер из аэропорта, водитель супер"],
    "beauty": ["Записалась, спасибо!"],
}


def test_no_sphere_loses_a_word_of_the_base_and_thanks_for_past_orders_are_left_alone():
    for niche in ("hotel", "yurts", "leisure", "tours", "events", "florist", "water", "restaurant", "taxi"):
        assert set(ig_comments.DEFAULT_KEYWORDS.split(", ")) <= set(ig_comments.default_keywords(niche).split(", ")), niche
    for niche, comments in LOST.items():
        for text in comments:
            assert ig_comments.wanted(_b(niche), text), (niche, text)
    for niche, comments in THANKS.items():
        for text in comments:
            assert not ig_comments.wanted(_b(niche), text), (niche, text)
    assert ig_comments.wanted(_b("florist"), "Заказала вчера, когда доставка")  # thanks, then a question: answered


def test_a_question_after_a_past_order_is_answered_by_the_verb_it_opens_with():
    """The second review of 16 Dec: past-tense stems in the closing list hid the keyword they carried, so a real
    question with no «?» that opened with it lost its Direct reply (it had one before)."""
    asked = {"bakery": "Заказали торт на субботу, когда можно забрать",
             "hotel": "Бронировали номер на август, можно ли перенести на сентябрь",
             "beauty": "Записалась на пятницу, можно перенести на субботу",
             "florist": "Заказала букет на 8 марта, хочу ещё один такой же"}
    for niche, text in asked.items():
        assert ig_comments.wanted(_b(niche), text), (niche, text)
    for niche, text in (("hotel", "Бронировали номер в августе, всё понравилось"),
                        ("florist", "Заказала у вас букет — очень красивый"), ("beauty", "Записалась, спасибо!")):
        assert not ig_comments.wanted(_b(niche), text), (niche, text)
