"""The app says whether customers get the AI's answers right now, as the panel's first chip does (app.ai_state).

Until now the owner's app said nothing when the AI did not answer for a reason other than payment: the owner's switch
in the panel was off, or the model failed for everyone (no key on the server, an empty balance) and customers got
«Извините, сейчас не получается ответить» while their messages arrived as leads nobody in the app was told to answer.
"""

from sqlmodel import select

from joop import db, health
from joop.agent.llm import LLMError
from joop.models import Business, PanelUser, Staff
from joop.security import hash_password

from .conftest import NOW_UTC
from .test_mobile import auth, client, sign_in  # noqa: F401 - the client fixture
from .test_period_banner import at, trial  # noqa: F401 - the clock fixture


def _ai(client, token: str) -> str:
    return client.get("/api/mobile/summary", headers=auth(token)).json()["ai"]


def test_a_business_whose_ai_answers(client, business):
    assert _ai(client, sign_in(client).json()["token"]) == "ok"


def test_the_owners_switch(client, business):
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.bot_enabled = False
        s.add(b)
        s.commit()
    assert _ai(client, sign_in(client).json()["token"]) == "off"


def test_the_subscription(client, business, at):  # noqa: F811
    trial(business.id)
    at(25)  # the trial and its days of grace are over: the period line says why and how to pay
    summary = client.get("/api/mobile/summary", headers=auth(sign_in(client).json()["token"])).json()
    assert summary["ai"] == "stopped" and summary["period"]["level"] == "error"


def test_a_server_without_its_model_key(client, business, rt):
    rt._llm = None  # a real server has only the model its key opens, and this one has none
    assert rt.settings.model_key == ""
    # not «down»: the app said «сбой на стороне сервиса» while the panel said «нет ключа» (independent review, 4 Dec)
    assert _ai(client, sign_in(client).json()["token"]) == "nokey"


def test_a_model_failing_for_everyone_and_back(client, business):
    health.reset()
    try:
        for _ in range(health.ALERT_AFTER):  # the provider refuses every call: what an empty balance looks like
            health.record_failure(LLMError("Your credit balance is too low"), NOW_UTC)
        token = sign_in(client).json()["token"]
        assert _ai(client, token) == "down"
        health.record_success(NOW_UTC)
        assert _ai(client, token) == "ok"
    finally:
        health.reset()


def test_staff_see_it_too(client, business, rt):
    with db.new_session() as s:
        staff = s.exec(select(Staff).where(Staff.business_id == business.id)).first()
        s.add(PanelUser(business_id=business.id, name="Айгерим", login="aigerim", password_hash=hash_password("staff-pass-1"),
                        staff_id=staff.id))
        s.commit()
    rt._llm = None
    assert _ai(client, sign_in(client, user="aigerim", password="staff-pass-1").json()["token"]) == "nokey"


def test_the_old_lines_stay(client, business):
    token = sign_in(client).json()["token"]
    summary = client.get("/api/mobile/summary", headers=auth(token)).json()
    assert set(summary) == {"today", "tomorrow", "week", "next", "deposits", "period", "holiday", "ai"}
