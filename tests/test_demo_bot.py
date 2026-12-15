"""DEMO_TELEGRAM_TOKEN: the demo server's Telegram bot answers for one example company after every restart.

A free PaaS instance loses its database on every sleep and deploy, and with it a bot's token and the secret its
webhook is checked by. A bot connected in an example's panel answered until the first quiet 15 minutes; then somebody
had to paste the token again before every showing."""

import dataclasses

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, demo_companies
from joop import signup as signup_module
from joop.config import settings_from_env
from joop.models import Business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_saas import owner_login, saas_settings  # noqa: F401  (fixtures)

BOT_TOKEN = "123456789:" + "A" * 35  # the shape BotFather gives; put together here so no scanner takes it for a real one
UPDATE = {"update_id": 1, "message": {"message_id": 5, "chat": {"id": 1001, "type": "private"},
                                      "from": {"id": 1001, "first_name": "Айбек"}, "text": "Здравствуйте"}}


def demo_settings(saas_settings, company="", token=BOT_TOKEN, companies="restaurant, dental"):  # noqa: F811
    return dataclasses.replace(saas_settings, demo_companies=companies, demo_password="show-pass-12345",
                               demo_telegram_token=token, demo_telegram_company=company)


def telegram(rt, username="joop_demo_bot"):
    """Telegram as the server sees it: it knows the bot, and remembers where the bot's messages are to be sent."""
    rt.tg.asked, rt.tg.webhooks = [], []
    rt.tg.get_me = lambda: (rt.tg.asked.append("getMe"), {"username": username} if username else None)[1]
    rt.tg.set_webhook = lambda url, secret: (rt.tg.webhooks.append((url, secret)), True)[1]
    return rt.tg


def company(slug: str) -> Business:
    with db.new_session() as s:
        return s.exec(select(Business).where(Business.slug == slug)).one()


def test_after_a_start_on_an_empty_database_the_demo_bot_answers_for_the_first_example(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    rt.settings = settings
    tg = telegram(rt)
    with TestClient(create_app(settings, rt)) as c:  # the server starts: nobody opens a panel or pastes a token
        cafe, dental = company("demo-restaurant"), company("demo-dental")
        assert (cafe.telegram_bot_token, cafe.telegram_bot_username) == (BOT_TOKEN, "joop_demo_bot")
        assert (dental.telegram_bot_token, dental.telegram_bot_username) == ("", "")
        # Telegram is told to send the bot's messages to this server, to this company
        assert tg.webhooks == [("https://joop.test/webhooks/telegram/demo-restaurant", cafe.telegram_secret)]
        # a customer writes to the bot: the AI answers
        assert c.post("/webhooks/telegram/demo-restaurant", json=UPDATE).status_code == 403  # not Telegram
        r = c.post("/webhooks/telegram/demo-restaurant", json=UPDATE, headers={"X-Telegram-Bot-Api-Secret-Token": cafe.telegram_secret})
        assert r.status_code == 200 and tg.sent == [("1001", "Здравствуйте! Чем помочь?")]
        # and the company's page sends customers to the bot
        assert "https://t.me/joop_demo_bot" in c.get("/m/demo-restaurant").text
        assert "https://t.me/joop_demo_bot" not in c.get("/m/demo-dental").text


def test_the_webhook_s_secret_is_the_same_after_every_restart(saas_settings, rt, engine):  # noqa: F811
    """A restart makes the examples anew. With a secret drawn at random each time, a message Telegram was already
    carrying when the server woke (the very message that woke it) was refused; and if the call that points the bot
    here failed once, the bot stayed deaf until the next restart. The secret now depends only on the server's own
    secret and the company, so what Telegram knows stays right."""
    settings = demo_settings(saas_settings)
    secret = demo_companies.bot_secret(settings, "demo-restaurant")
    assert secret == demo_companies.bot_secret(settings, "demo-restaurant") and len(secret) >= 32
    assert secret != demo_companies.bot_secret(settings, "demo-dental")
    assert secret != demo_companies.bot_secret(dataclasses.replace(settings, session_secret="another-server-secret-0123456789"), "demo-restaurant")
    assert settings.session_secret not in secret and BOT_TOKEN not in secret
    telegram(rt)
    with db.new_session() as s:
        demo_companies.seed(s, settings, NOW_UTC)
        random_one = company("demo-restaurant").telegram_secret
        assert demo_companies.connect_bot(s, rt, settings) == "joop_demo_bot"
    assert company("demo-restaurant").telegram_secret == secret != random_one
    assert rt.tg.webhooks == [("https://joop.test/webhooks/telegram/demo-restaurant", secret)]


def test_the_example_the_bot_answers_for_can_be_named(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings, company=" Demo-Dental ")
    rt.settings = settings
    tg = telegram(rt)
    with TestClient(create_app(settings, rt)):
        assert company("demo-dental").telegram_bot_username == "joop_demo_bot"
        assert company("demo-restaurant").telegram_bot_token == ""
        assert [url for url, _ in tg.webhooks] == ["https://joop.test/webhooks/telegram/demo-dental"]


def test_only_an_example_gets_the_demo_bot(saas_settings, rt, engine):  # noqa: F811
    """A real company is never given a bot from the server's settings: its owner connects their own in the panel."""
    tg = telegram(rt)
    with db.new_session() as s:
        signup_module.register(s, slug="dent-plus", name="Дент Плюс", niche="dental", phone="0555 123 457",
                               password="long-password", trial_days=14, now=NOW_UTC, contact_name="Айбек")
        s.commit()
        for named in ("dent-plus", "no-such-company", ""):
            assert demo_companies.connect_bot(s, rt, demo_settings(saas_settings, company=named)) == ""
    assert company("dent-plus").telegram_bot_token == "" and tg.asked == [] and tg.webhooks == []


def test_a_token_telegram_refuses_is_not_saved_and_the_server_starts(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    rt.settings = settings
    tg = telegram(rt, username="")  # Telegram does not know this token
    with TestClient(create_app(settings, rt)) as c:
        assert c.get("/health").json() == {"ok": True}
        cafe = company("demo-restaurant")
        assert (cafe.telegram_bot_token, cafe.telegram_bot_username) == ("", "") and tg.webhooks == []
    with db.new_session() as s:  # words that are not a token at all are not sent to Telegram
        tg.asked.clear()
        assert demo_companies.connect_bot(s, rt, demo_settings(saas_settings, token="not-a-token")) == ""
        assert tg.asked == []


def test_a_failure_to_connect_the_bot_does_not_stop_the_server(saas_settings, rt, engine, monkeypatch):  # noqa: F811
    def broken(*_args, **_kwargs):
        raise RuntimeError("Telegram is far away today")

    monkeypatch.setattr(demo_companies, "connect_bot", broken)
    settings = demo_settings(saas_settings)
    rt.settings = settings
    with TestClient(create_app(settings, rt)) as c:
        assert c.get("/health").json() == {"ok": True}
        assert company("demo-restaurant").telegram_bot_token == ""  # the examples are there all the same


def test_a_server_that_kept_its_database_points_the_bot_here_again(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    tg = telegram(rt)
    with db.new_session() as s:
        demo_companies.seed(s, settings, NOW_UTC)
        assert demo_companies.connect_bot(s, rt, settings) == "joop_demo_bot"
    with db.new_session() as s:  # the next start: the same bot, the same company, the same address and secret
        assert demo_companies.connect_bot(s, rt, settings) == "joop_demo_bot"
    assert len(tg.webhooks) == 2 and tg.webhooks[0] == tg.webhooks[1]
    with db.new_session() as s:  # another example is named now: the bot moves to it, one bot cannot answer for two
        assert demo_companies.connect_bot(s, rt, demo_settings(saas_settings, company="demo-dental")) == "joop_demo_bot"
    cafe, dental = company("demo-restaurant"), company("demo-dental")
    assert (cafe.telegram_bot_token, cafe.telegram_bot_username) == ("", "")
    assert (dental.telegram_bot_token, dental.telegram_bot_username) == (BOT_TOKEN, "joop_demo_bot")
    assert tg.webhooks[-1] == ("https://joop.test/webhooks/telegram/demo-dental", dental.telegram_secret)


def test_a_start_that_cannot_reach_telegram_leaves_everything_as_it_was(saas_settings, rt, engine):  # noqa: F811
    """Found by the independent review of 15 Dec: the new secret was saved before Telegram was asked, so after a start
    that could not reach Telegram a bot the example already had kept its token but lost its messages (403)."""
    settings = demo_settings(saas_settings)
    rt.settings = settings
    own = "987654321:" + "B" * 35
    with db.new_session() as s:
        demo_companies.seed(s, settings, NOW_UTC)
        cafe = s.exec(select(Business).where(Business.slug == "demo-restaurant")).one()
        cafe.telegram_bot_token, cafe.telegram_bot_username = own, "own_bot"  # connected in the example's panel earlier
        s.add(cafe)
        s.commit()
    before = company("demo-restaurant").telegram_secret
    tg = telegram(rt, username="")  # Telegram does not answer at this start
    with db.new_session() as s:
        assert demo_companies.connect_bot(s, rt, settings) == ""
    cafe = company("demo-restaurant")
    assert (cafe.telegram_bot_token, cafe.telegram_bot_username, cafe.telegram_secret) == (own, "own_bot", before)
    with TestClient(create_app(settings, rt, init=False)) as c:  # its own bot's messages still come in
        r = c.post("/webhooks/telegram/demo-restaurant", json=UPDATE, headers={"X-Telegram-Bot-Api-Secret-Token": before})
        assert r.status_code == 200 and tg.sent == [("1001", "Здравствуйте! Чем помочь?")]


def test_the_demo_bot_s_own_secret_is_not_touched_by_a_later_start(saas_settings, rt, engine):  # noqa: F811
    """On a database that is kept, the example that has the demo bot keeps the secret Telegram was given, whether the
    next start reaches Telegram or not and whatever the server's own secret is by then (SESSION_SECRET unset: a new
    one at every start)."""
    settings = demo_settings(saas_settings)
    tg = telegram(rt)
    with db.new_session() as s:
        demo_companies.seed(s, settings, NOW_UTC)
        assert demo_companies.connect_bot(s, rt, settings) == "joop_demo_bot"
    given = company("demo-restaurant").telegram_secret
    later = dataclasses.replace(settings, session_secret="a-new-secret-at-every-start-0123456789")
    telegram(rt, username="")  # this start cannot reach Telegram
    with db.new_session() as s:
        assert demo_companies.connect_bot(s, rt, later) == ""
    cafe = company("demo-restaurant")
    assert (cafe.telegram_bot_token, cafe.telegram_bot_username, cafe.telegram_secret) == (BOT_TOKEN, "joop_demo_bot", given)
    tg = telegram(rt)  # and this one can: Telegram is told the same secret again
    with db.new_session() as s:
        assert demo_companies.connect_bot(s, rt, later) == "joop_demo_bot"
    assert tg.webhooks == [("https://joop.test/webhooks/telegram/demo-restaurant", given)]
    # another example is named while Telegram is away: the bot stays where it answers
    telegram(rt, username="")
    with db.new_session() as s:
        assert demo_companies.connect_bot(s, rt, dataclasses.replace(later, demo_telegram_company="demo-dental")) == ""
    cafe, dental = company("demo-restaurant"), company("demo-dental")
    assert (cafe.telegram_bot_token, cafe.telegram_bot_username) == (BOT_TOKEN, "joop_demo_bot")
    assert (dental.telegram_bot_token, dental.telegram_bot_username) == ("", "")


def test_without_a_token_telegram_is_not_asked(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings, token="")
    rt.settings = settings
    tg = telegram(rt)
    with TestClient(create_app(settings, rt)):
        assert company("demo-restaurant").telegram_bot_token == "" and tg.asked == [] and tg.webhooks == []


def test_the_founder_s_console_names_the_demo_bot(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    rt.settings = settings
    telegram(rt)
    with TestClient(create_app(settings, rt)) as c:
        owner_login(c)
        home = c.get("/owner").text
        assert ('Telegram-бот показа <a href="https://t.me/joop_demo_bot" target="_blank" rel="noopener">@joop_demo_bot</a> '
                "отвечает за «Демо Кафе Ала-Тоо»") in home
    with db.new_session() as s:  # without the bot the console says nothing of one
        b = s.exec(select(Business).where(Business.slug == "demo-restaurant")).one()
        b.telegram_bot_token = b.telegram_bot_username = ""
        s.add(b)
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        owner_login(c)
        assert "Telegram-бот показа" not in c.get("/owner").text


def test_the_bot_s_settings_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("DEMO_TELEGRAM_TOKEN", f" {BOT_TOKEN} ")
    monkeypatch.setenv("DEMO_TELEGRAM_COMPANY", " Demo-Dental ")
    s = settings_from_env()
    assert (s.demo_telegram_token, s.demo_telegram_company) == (BOT_TOKEN, "demo-dental")
    monkeypatch.delenv("DEMO_TELEGRAM_TOKEN")
    monkeypatch.delenv("DEMO_TELEGRAM_COMPANY")
    s = settings_from_env()
    assert (s.demo_telegram_token, s.demo_telegram_company) == ("", "")
