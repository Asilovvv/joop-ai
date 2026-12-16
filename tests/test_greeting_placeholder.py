"""The settings' greeting field shows what an empty field sends: the sphere's own greeting (idea of #398, whose
greeting and contact ask landed in #455 and #466)."""

from fastapi.testclient import TestClient

from joop import db
from joop.agent.engine import default_greeting
from joop.niches import get_pack
from joop.presets import create_business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_web import csrf_of


def test_the_greeting_field_shows_the_spheres_default(engine, settings, rt):
    for niche in ("water", "hotel", "dental"):
        with db.new_session() as s:
            create_business(s, slug=f"gp-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
            s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        for niche, words in (("water", "что хотите заказать"), ("hotel", "даты и сколько вас будет"), ("dental", "что беспокоит")):
            c.cookies.clear()
            c.post("/login", data={"slug": f"gp-{niche}", "password": "pass-12345", "csrf": csrf_of(c.get("/login").text)})
            page = c.get("/panel/settings").text
            expected = default_greeting(get_pack(niche)).format(name="Тест")
            assert f'name="greeting" placeholder="{expected}"' in page and words in expected, niche
