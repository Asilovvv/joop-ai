"""The features page promises voice messages only where the server can hear them (a pass over Joop's own site,
17 Dec): speech-to-text needs an account (STT_PROVIDER, joop/voice.py); without it a voice message goes to the team as
a request, so «Голосовое сообщение клиента распознаётся» was not true for a business signing up there."""

import dataclasses

from fastapi.testclient import TestClient

from joop.web.app import create_app


def _page(settings, rt) -> str:
    with TestClient(create_app(settings, rt, init=False)) as c:
        return c.get("/vozmozhnosti").text


def test_voice_is_promised_only_with_speech_to_text(settings, rt, engine):
    off = _page(dataclasses.replace(settings, stt_provider="", stt_api_key=""), rt)
    assert "Понимает голосовые" not in off
    assert "Голосовые сообщения ИИ пока не слушает." in off and "в «Заявках»" in off
    on = _page(dataclasses.replace(settings, stt_provider="elevenlabs", stt_api_key="test-key"), rt)
    assert "Понимает голосовые" in on and "пока не слушает" not in on
    assert "Отвечает на комментарии" in off and "Отвечает на комментарии" in on  # the other cards stay
