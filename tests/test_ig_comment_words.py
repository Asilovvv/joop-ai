"""The keywords that turn an Instagram comment into a Direct message follow the sphere (sweep of 16 Dec).

With the owner's field empty every business used a salon's list («запись», «записаться», «окно»): «Хочу заказать
букет на завтра» under a flower shop's post, «Хотим забронировать номер» under a hotel's or «Столик на субботу» under
a café's got no answer unless it held a «?». The field's example on «Каналы» showed the salon's words too."""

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
    assert ig_comments.wanted(hotel, "Хотим забронировать номер на выходные") and not ig_comments.wanted(hotel, "Хочу запись")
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
    assert "запись" not in ig_comments.default_keywords("florist")
