import dataclasses
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.agent.llm import AgentReply
from joop.models import Business, Conversation, Message
from joop.web import demo
from joop.web.app import create_app
from joop.web.saas import unique_slug

from .conftest import NOW_UTC


@pytest.fixture
def site(settings, rt, engine):
    demo._by_address.clear()
    s = dataclasses.replace(settings, anthropic_api_key="test-key", site_demo_daily_limit=300, owner_password="owner-pass-123")
    rt.settings = s
    with TestClient(create_app(s, rt, init=False)) as c:
        yield c


def page_csrf(client) -> str:
    return re.search(r'<meta name="csrf" content="([^"]+)"', client.get("/").text).group(1)


def say(client, text, key="salon", csrf=None):
    return client.post("/demo/chat", json={"key": key, "text": text, "csrf": csrf or page_csrf(client)})


def test_landing_offers_the_live_chat_only_with_a_key(site, settings, rt, engine):
    assert 'class="composer" data-composer' in site.get("/").text
    off = dataclasses.replace(settings, anthropic_api_key="", site_demo_daily_limit=300)
    with TestClient(create_app(off, rt, init=False)) as c:
        assert 'class="composer" data-composer' not in c.get("/").text


def test_landing_offers_the_live_chat_on_the_second_provider_too(settings, rt, engine):
    """deploy/setup.sh can start a server on Gemini (LLM_PROVIDER=openai): it has no Anthropic key, and the page asked
    for that one by name, so the site of such a server never showed «Напишите сами — ответит настоящий ИИ»."""
    gemini = dataclasses.replace(settings, anthropic_api_key="", llm_provider="openai", llm_api_key="k", site_demo_daily_limit=300,
                                 llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai")
    with TestClient(create_app(gemini, rt, init=False)) as c:
        assert 'class="composer" data-composer' in c.get("/").text
    for unusable in (dataclasses.replace(gemini, llm_api_key=""), dataclasses.replace(gemini, llm_base_url=""),
                     dataclasses.replace(gemini, llm_api_key="", anthropic_api_key="a-key-this-server-does-not-use")):
        with TestClient(create_app(unusable, rt, init=False)) as c:
            assert 'class="composer" data-composer' not in c.get("/").text


def test_visitor_talks_to_the_real_engine_of_a_hidden_demo_business(site, llm):
    llm.replies = [AgentReply("Маникюр с покрытием — 1 200 сом."), AgentReply("Записать вас?")]
    r = say(site, "Сколько стоит маникюр?")
    assert r.status_code == 200 and r.json()["reply"] == "Маникюр с покрытием — 1 200 сом." and r.json()["left"] == demo.PER_SESSION - 1
    assert "Салон" in llm.calls[0]["system"]  # the demo salon's own data went to the model
    say(site, "А завтра?")
    with db.new_session() as s:
        b = s.exec(select(Business).where(Business.slug == "site-demo-salon")).one()
        convs = s.exec(select(Conversation).where(Conversation.business_id == b.id)).all()
        assert len(convs) == 1 and convs[0].chat_id.startswith("site-salon-") and convs[0].channel == "console"
    # The second message continued the same conversation.
    assert len(llm.calls[1]["messages"]) > len(llm.calls[0]["messages"])
    # Hidden from the founder console.
    token = re.search(r'name="csrf" value="([^"]+)"', site.get("/owner/login").text).group(1)
    site.post("/owner/login", data={"password": "owner-pass-123", "csrf": token})
    assert "site-demo-salon" not in site.get("/owner").text


def test_limits_per_session_and_per_day(site, llm, settings, rt):
    csrf = page_csrf(site)
    for _ in range(demo.PER_SESSION):
        assert say(site, "Привет", csrf=csrf).status_code == 200
    r = say(site, "Ещё", csrf=csrf)
    assert r.status_code == 429 and "закончились" in r.json()["error"]

    low = dataclasses.replace(settings, anthropic_api_key="test-key", site_demo_daily_limit=2)
    with TestClient(create_app(low, rt, init=False)) as c:  # the site already has 16 visitor messages today
        r = say(c, "Привет")
        assert r.status_code == 429 and "лимит" in r.json()["error"]


def test_bad_requests(site):
    assert say(site, "Привет", key="casino").status_code == 400
    assert say(site, "   ").status_code == 400
    assert site.post("/demo/chat", json={"key": "salon", "text": "Привет", "csrf": "wrong"}).status_code == 403


def test_demo_slugs_are_reserved(engine):
    with db.new_session() as s:
        assert unique_slug(s, "Site Demo Salon").startswith("c-site-demo")


def test_demo_slots_are_refreshed(site, llm):
    say(site, "Привет", key="clinic")
    with db.new_session() as s:
        b = s.exec(select(Business).where(Business.slug == "site-demo-clinic")).one()
        from joop.models import Slot

        before = len(s.exec(select(Slot).where(Slot.business_id == b.id)).all())
        demo._refreshed.clear()
        demo.demo_business(s, "clinic")  # same week: nothing new, nothing doubled
        assert len(s.exec(select(Slot).where(Slot.business_id == b.id)).all()) == before > 0
        assert s.exec(select(Message).where(Message.business_id == b.id, Message.role == "customer")).one().text == "Привет"


def test_funnel_counts_demo_visitors_and_signups_after_the_demo(site, llm):
    from datetime import timedelta

    from joop.timeutil import utcnow

    say(site, "Привет", key="salon")
    say(site, "А цены?", key="cafe")  # same browser, second demo: still one visitor
    token = re.search(r'name="csrf" value="([^"]+)"', site.get("/signup").text).group(1)
    site.post("/signup", data={"name": "Салон Гүл", "niche": "beauty", "contact_name": "Айгуль", "phone": "0555 111 222",
                               "password": "long-password", "csrf": token})
    with TestClient(site.app) as other:  # a browser that never used the demo
        token = re.search(r'name="csrf" value="([^"]+)"', other.get("/signup").text).group(1)
        other.post("/signup", data={"name": "Кафе Нур", "niche": "restaurant", "contact_name": "Бакыт", "phone": "0700 111 222",
                                    "password": "long-password", "csrf": token})
    with db.new_session() as s:
        f = demo.funnel(s, utcnow() - timedelta(days=30))
    assert (f.visitors, f.messages, f.signups, f.after_demo, f.conversion) == (1, 2, 2, 1, 100)
    token = re.search(r'name="csrf" value="([^"]+)"', site.get("/owner/login").text).group(1)
    site.post("/owner/login", data={"password": "owner-pass-123", "csrf": token})
    page = site.get("/owner").text
    assert "Сайт: живое демо за 30 дней" in page and "100%" in page


def test_founder_sees_what_visitors_ask_in_the_demo(site, llm):
    from datetime import timedelta

    from joop.timeutil import utcnow

    say(site, "Сколько стоит маникюр?", key="salon")
    say(site, "Эртең саат канчада ачыласыз?", key="cafe")
    say(site, "<b>Привет</b>" + " длинный текст" * 40, key="clinic")
    with db.new_session() as s:
        q = demo.recent_questions(s, utcnow() - timedelta(days=30))
    assert q.items[0].text.startswith("<b>Привет</b>") and q.items[1].text == "Эртең саат канчада ачыласыз?"
    assert [i.kyrgyz for i in q.items] == [False, True, False]
    assert [i.demo for i in q.items] == ["Стоматология «Ак-Тиш»", "Кафе «Ала-Тоо»", "Салон «Айгерим»"]  # newest first
    assert (q.total, q.kyrgyz, q.kyrgyz_pct) == (3, 1, 33)
    token = re.search(r'name="csrf" value="([^"]+)"', site.get("/owner/login").text).group(1)
    site.post("/owner/login", data={"password": "owner-pass-123", "csrf": token})
    page = site.get("/owner").text
    assert "Что спрашивают в демо" in page and "Эртең саат канчада ачыласыз?" in page
    assert "<b>Привет</b>" not in page and "&lt;b&gt;Привет&lt;/b&gt;" in page  # visitor text is escaped
    assert "длинный текст" * 30 not in page  # long messages are cut in the table
    assert "на кыргызском: 1 из 3 (33%)" in page


def test_demo_questions_block_is_hidden_until_someone_writes(site):
    token = re.search(r'name="csrf" value="([^"]+)"', site.get("/owner/login").text).group(1)
    site.post("/owner/login", data={"password": "owner-pass-123", "csrf": token})
    assert "Что спрашивают в демо" not in site.get("/owner").text


def test_a_failing_model_is_not_offered_to_visitors(site, llm, rt):
    """Review of #321–#327: with the model failing, the site still offered «Напишите сами — ответит настоящий ИИ», and
    a visitor's message got «Я передал ваше сообщение администратору» from a demo business that nobody reads."""
    from joop import health
    from joop.agent.llm import LLMError

    llm.replies = [LLMError("Your credit balance is too low")] * health.ALERT_AFTER
    for n in range(health.ALERT_AFTER):
        r = say(site, f"Сколько стоит маникюр? {n}")
        assert r.status_code == 503 and r.json() == {"error": demo.UNAVAILABLE}
    assert 'class="composer" data-composer' not in site.get("/").text  # the model fails one call after another

    assert health.probe(rt, NOW_UTC + timedelta(minutes=5)) is True  # the server's own call: the model answers again
    assert 'class="composer" data-composer' in site.get("/").text
    llm.replies = [AgentReply("Маникюр с покрытием — 1 200 сом.")]
    r = say(site, "Сколько стоит маникюр?")
    assert r.json()["reply"] == "Маникюр с покрытием — 1 200 сом." and r.json()["left"] == demo.PER_SESSION - 1  # failures were not counted



def test_failed_demo_answers_do_not_use_up_the_sites_daily_limit(site, llm, settings, rt):
    """Review of #329: five failed answers made the next, answered message a 429 «лимит исчерпан» for a day, and a
    browser's failures were all stored. A failed answer is not stored, so it counts against neither limit."""
    from joop.agent.llm import AgentReply, LLMError

    low = dataclasses.replace(settings, anthropic_api_key="test-key", site_demo_daily_limit=5)
    llm.replies = [LLMError("Your credit balance is too low")] * 5
    with TestClient(create_app(low, rt, init=False)) as c:
        csrf = page_csrf(c)
        assert [say(c, f"Сколько стоит маникюр? {n}", csrf=csrf).status_code for n in range(5)] == [503] * 5
        llm.replies = [AgentReply("Маникюр с покрытием — 1 200 сом.")]
        r = say(c, "Сколько стоит маникюр?", csrf=csrf)
        assert r.status_code == 200 and r.json()["reply"] == "Маникюр с покрытием — 1 200 сом."
