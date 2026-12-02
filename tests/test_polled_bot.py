"""A bot this process polls for (python -m joop dev, which demo.command runs) connects in «Каналы» without https.

The show of 3 December runs on a laptop with plain http. Its bot answers through long polling, yet pasting the token
said in red «Чтобы бот отвечал, серверу нужен адрес https», and the webhook button would have pointed Telegram at an
address it cannot reach, stopping the polling the bot answers by. Runtime.polled names the businesses polled here.
"""

import dataclasses

from fastapi.testclient import TestClient

from joop import db
from joop.models import Business
from joop.web.app import create_app

from .test_saas import csrf_of
from .test_web import login

TOKEN = "123456789:" + "P" * 35


def _plain_http(settings):
    return dataclasses.replace(settings, public_base_url="http://192.168.1.20:8000")


def test_a_polled_bot_connects_without_https(business, settings, rt):
    settings = _plain_http(settings)
    rt.settings = settings
    rt.polled.add(business.id)
    rt.tg.get_me = lambda: {"username": "demo_clinic_bot"}
    hooks = []
    rt.tg.set_webhook = lambda url, secret: hooks.append(url) or True
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = login(c)
        page = c.post("/panel/setup/telegram", data={"token": TOKEN, "back": "/panel/channels", "csrf": token}).text
        assert "Бот @demo_clinic_bot подключён. Напишите ему — ИИ ответит." in page and "нужен адрес https" not in page
        assert "Этот компьютер сам забирает сообщения бота у Telegram" in page
        assert "вебхук не нужен" in c.post("/panel/channels/telegram/webhook", data={"csrf": csrf_of(page)}).text
    assert hooks == []  # a webhook would stop the polling
    with db.new_session() as s:
        b = s.get(Business, business.id)
        assert b.telegram_bot_token == TOKEN and b.telegram_bot_username == "demo_clinic_bot"


def test_a_server_without_https_still_says_what_its_bot_needs(business, settings, rt):
    settings = _plain_http(settings)
    rt.settings = settings  # not polled here: a server
    rt.tg.get_me = lambda: {"username": "demo_clinic_bot"}
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = login(c)
        page = c.post("/panel/setup/telegram", data={"token": TOKEN, "back": "/panel/channels", "csrf": token}).text
        assert "серверу нужен адрес https" in page and "сам забирает сообщения" not in page
        assert "Нужен PUBLIC_BASE_URL с https" in c.post("/panel/channels/telegram/webhook", data={"csrf": csrf_of(page)}).text


def test_dev_polls_for_its_business(business, monkeypatch):
    from joop.__main__ import main

    polled = []
    monkeypatch.setattr("uvicorn.run", lambda app, host, port: polled.append(app))
    monkeypatch.setattr("joop.channels.polling.TelegramPoller.start", lambda self: polled.append(set(self.rt.polled)))
    monkeypatch.setattr("joop.channels.polling.TelegramPoller.stop", lambda self: None)
    assert main(["dev", "--slug", "aktish"]) == 0
    assert polled[0] == {business.id}
