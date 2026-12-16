"""«Разбор недели» in the app (joop/web/mobile.py): the same dialogues and the same two answers as the panel's
«Вопросы» → «Разбор недели» (joop/weekly_review.py)."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import Conversation, Faq, PanelUser, Staff
from joop.presets import create_business
from joop.security import hash_password
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_mobile import auth, sign_in
from .test_weekly_review import ASKED, _dialogue


def test_the_app_lists_the_week_s_dialogues_and_teaches_the_ai_from_one(business, settings, rt):
    first = _dialogue(business.id, "a", ASKED, timedelta(hours=5))
    second = _dialogue(business.id, "k", [("customer", "Тиш агартуу канча турат?"), ("ai", "5 000 сомдон баштап.")],
                       timedelta(hours=6), channel="whatsapp", name="")
    with TestClient(create_app(settings, rt, init=False)) as c:
        headers = auth(sign_in(c).json()["token"])
        items = c.get("/api/mobile/review", headers=headers).json()["items"]
        assert [i["id"] for i in items] == [first, second]
        assert items[0] == {
            "id": first, "at": items[0]["at"], "at_local": items[0]["at_local"], "channel": "telegram", "customer": "Айбек", "kyrgyz": False,
            "question": "Сколько стоит отбеливание зубов?",
            "lines": [{"role": "customer", "text": ASKED[0][1]}, {"role": "ai", "text": ASKED[1][1]}]}
        assert items[0]["at"] == (NOW_UTC - timedelta(hours=5)).isoformat() + "Z"  # the AI's reply, UTC as every app time
        assert items[0]["at_local"] == (NOW_UTC + timedelta(hours=1)).isoformat()  # and on Bishkek's clock (UTC+6)
        assert items[1]["kyrgyz"] is True and items[1]["channel"] == "whatsapp" and items[1]["customer"] == ""

        r = c.post(f"/api/mobile/review/{first}", headers=headers, json={"action": "teach", "question": "Сколько стоит?"})
        assert r.status_code == 422 and "Напишите вопрос и ответ" in r.json()["error"]  # no answer: nothing is saved
        r = c.post(f"/api/mobile/review/{first}", headers=headers, json={
            "action": "teach", "question": "Сколько стоит отбеливание?", "answer": "Opalescence — 7 000 сом, занимает час."})
        assert r.status_code == 200 and r.json()["saved"] is True and [i["id"] for i in r.json()["items"]] == [second]
        r = c.post(f"/api/mobile/review/{second}", headers=headers, json={"action": "ok"})
        assert r.json() == {"items": [], "saved": False}
        assert c.post(f"/api/mobile/review/{second}", headers=headers, json={"action": "bogus"}).status_code == 422
    with db.new_session() as s:
        faq = s.exec(select(Faq).where(Faq.business_id == business.id, Faq.question == "Сколько стоит отбеливание?")).one()
        assert faq.answer == "Opalescence — 7 000 сом, занимает час."
        assert s.get(Conversation, first).ai_checked_at == NOW_UTC and s.get(Conversation, second).ai_checked_at == NOW_UTC


def test_the_review_is_the_whole_business_s_and_only_its_own(business, settings, rt):
    mine = _dialogue(business.id, "a", ASKED, timedelta(hours=5))
    with db.new_session() as s:
        other = create_business(s, slug="other", name="Другая", password="other-pass-1", niche="dental", demo=True, now_utc=NOW_UTC)
        person = s.exec(select(Staff).where(Staff.business_id == business.id)).first()
        s.add(PanelUser(business_id=business.id, name="Айгерим", login="aigerim", staff_id=person.id,
                        password_hash=hash_password("master-pass-1")))
        s.commit()
        other_id = other.id
    theirs = _dialogue(other_id, "x", ASKED, timedelta(hours=5))
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert c.get("/api/mobile/review").status_code == 401
        # who is asking is checked before what was sent: no sign-in is 401 even with words the route would refuse
        assert c.post(f"/api/mobile/review/{mine}", json={"action": "nonsense"}).status_code == 401
        headers = auth(sign_in(c).json()["token"])
        assert c.post(f"/api/mobile/review/{theirs}", headers=headers, json={"action": "ok"}).status_code == 404
        # and whose dialogue it is, too: another business's is «not found» whatever the words, its own is asked to fix them
        assert c.post(f"/api/mobile/review/{theirs}", headers=headers, json={"action": "nonsense"}).status_code == 404
        assert c.post(f"/api/mobile/review/{mine}", headers=headers, json={"action": "nonsense"}).status_code == 422
        master = auth(sign_in(c, password="master-pass-1", user="aigerim").json()["token"])
        assert c.get("/api/mobile/review", headers=master).status_code == 403  # the whole business's dialogues
        assert c.post(f"/api/mobile/review/{mine}", headers=master, json={"action": "ok"}).status_code == 403
    with db.new_session() as s:
        assert s.get(Conversation, theirs).ai_checked_at is None and s.get(Conversation, mine).ai_checked_at is None
