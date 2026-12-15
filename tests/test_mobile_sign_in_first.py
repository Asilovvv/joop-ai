"""Who is asking comes before what was sent, and a new company password signs the app out (joop/web/mobile.py).

Found by an independent review of #420 and #421: docs/security.md said «without a token every route of the app's
staff side answers 401» and «a changed password ends every token issued before it», and neither held as written.

- Two routes looked at the request first: the test chat answered 422 «Напишите сообщение» to an empty message, and a
  repair job 400 «Нет такого статуса», to a caller with no token at all. Nothing of a business was shown, but the order
  was the wrong one, and the next such route could show something.
- A staff member's token kept only her own password's mark. After the owner changed the company password — the step
  that signs everyone out of the panel — her app stayed signed in for the rest of its thirty days.
"""

import typing

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlmodel import select

from joop import db
from joop.models import PanelUser
from joop.security import hash_password
from joop.web import mobile as web_mobile
from joop.web.app import create_app

from .test_mobile import auth, sign_in
from .test_web import csrf_of, login

# The app's routes anyone may call: signing in and up, what a business can be, a business's public card for a customer.
OPEN = {"/api/mobile/login", "/api/mobile/signup", "/api/mobile/niches", "/api/mobile/places/{slug}"}


def _body_of(route: APIRoute) -> type[BaseModel] | None:
    for kind in typing.get_type_hints(route.endpoint).values():
        if isinstance(kind, type) and issubclass(kind, BaseModel):
            return kind
    return None


def _filled(model: type[BaseModel], word: str, number: int) -> dict:
    """Every field given, in its own type: a request the route can read, saying whatever `word` and `number` say."""
    body = {}
    for name, field in model.model_fields.items():
        kind = field.annotation
        kind = next((k for k in typing.get_args(kind) if k is not type(None)), kind) if typing.get_origin(kind) is typing.Union else kind
        origin = typing.get_origin(kind) or kind
        body[name] = (word if origin is str else bool(number) if origin is bool else number if origin in (int, float)
                      else [] if origin is list else {} if origin is dict else None)
    return body


def test_without_a_token_every_staff_route_of_the_app_says_sign_in_whatever_the_request_says(settings, rt, business):
    asked = []
    with TestClient(create_app(settings, rt, init=False)) as c:
        for route in web_mobile.router.routes:  # the app's own router, asked through the whole server
            if not isinstance(route, APIRoute) or route.path in OPEN:
                continue
            assert route.path.startswith("/api/mobile/"), route.path
            model = _body_of(route)
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                # an empty word and a zero are what a route's own check is most likely to refuse: before, two did
                for word, number in (("", 0), ("нет такого", 999)):
                    path = route.path
                    for name in route.param_convertors:
                        path = path.replace("{" + name + "}", "1")
                    r = c.request(method, path, json=_filled(model, word, number) if model else None)
                    asked.append((method, route.path, repr(word), r.status_code))
    assert len({(m, p) for m, p, _, _ in asked}) > 55  # the survey saw the app's routes, not an empty router
    assert [a for a in asked if a[3] != 401] == []


def test_the_test_chat_and_a_repair_job_check_who_asks_before_what_was_sent(settings, rt, business):
    web_mobile._signups.clear()
    with db.new_session() as s:
        s.add(PanelUser(business_id=business.id, name="Айгерим", login="aigerim", password_hash=hash_password("master-pass-1"),
                        staff_id=1))
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        owner = auth(sign_in(c).json()["token"])
        master = auth(sign_in(c, password="master-pass-1", user="aigerim").json()["token"])
        # the test chat is the owner's: an empty message is «write something» for her, «not yours» for a master
        assert c.post("/api/mobile/try", json={"text": " "}).status_code == 401
        assert c.post("/api/mobile/try", headers=master, json={"text": " "}).status_code == 403
        assert c.post("/api/mobile/try", headers=owner, json={"text": " "}).status_code == 422

        def shop(name, phone):
            form = {"name": name, "niche": "repair", "phone": phone, "password": "demo-pass-123"}
            return auth(c.post("/api/mobile/signup", json=form).json()["token"])

        mine, theirs = shop("Ремонт Один", "+996700111501"), shop("Ремонт Два", "+996700111502")
        job = c.get("/api/mobile/jobs", headers=mine).json()["open"][0]["id"]
        wrong = {"status": "нет такого"}
        assert c.post(f"/api/mobile/jobs/{job}", json=wrong).status_code == 401
        assert c.post(f"/api/mobile/jobs/{job}", headers=owner, json=wrong).status_code == 404  # a clinic has no jobs
        assert c.post(f"/api/mobile/jobs/{job}", headers=theirs, json=wrong).status_code == 404  # another shop's job
        assert c.post(f"/api/mobile/jobs/{job}", headers=mine, json=wrong).status_code == 400  # her own: fix the word


def test_a_new_company_password_signs_the_staff_s_app_out_too(settings, rt, business):
    with db.new_session() as s:
        s.add(PanelUser(business_id=business.id, name="Администратор Гульнара", login="gulnara",
                        password_hash=hash_password("staff-pass-1")))
        s.commit()
    app = create_app(settings, rt, init=False)
    with TestClient(app) as phone, TestClient(app) as browser:
        owner = auth(sign_in(phone).json()["token"])
        staff = auth(sign_in(phone, password="staff-pass-1", user="gulnara").json()["token"])
        assert phone.get("/api/mobile/me", headers=owner).status_code == 200
        assert phone.get("/api/mobile/conversations", headers=staff).status_code == 200

        csrf = login(browser)  # the owner, in the panel
        changed = browser.post("/panel/settings/password", data={"current": "secret-pass", "new": "brand-new-pass-9", "csrf": csrf})
        assert "Пароль изменён. Все другие входы закрыты — и в панели, и в приложении." in changed.text

        assert phone.get("/api/mobile/me", headers=owner).status_code == 401
        assert phone.get("/api/mobile/conversations", headers=staff).status_code == 401  # was 200 for thirty days
        # each signs in again: the owner with the new password, she with her own, which nobody changed
        assert sign_in(phone).status_code == 401
        assert phone.get("/api/mobile/me", headers=auth(sign_in(phone, password="brand-new-pass-9").json()["token"])).status_code == 200
        again = auth(sign_in(phone, password="staff-pass-1", user="gulnara").json()["token"])
        assert phone.get("/api/mobile/conversations", headers=again).status_code == 200

        # her own new password ends her token and nobody else's
        owner = auth(sign_in(phone, password="brand-new-pass-9").json()["token"])
        with db.new_session() as s:
            row = s.exec(select(PanelUser).where(PanelUser.login == "gulnara")).one()
            row.password_hash = hash_password("staff-pass-2")
            s.add(row)
            s.commit()
        assert phone.get("/api/mobile/conversations", headers=again).status_code == 401
        assert phone.get("/api/mobile/me", headers=owner).status_code == 200
        assert csrf_of(browser.get("/login").text)  # the panel still serves its sign-in page
