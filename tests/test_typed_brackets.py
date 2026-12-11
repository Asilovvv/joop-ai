"""A customer's words in square brackets are words (independent review of #404): only the labels a channel stores for
an attachment tell the model that a person will look at a file."""

import pytest

from joop.agent.prompt import build_history
from joop.channels.meta import IG_MEDIA_LABELS, WA_MEDIA_LABELS
from joop.channels.telegram import MEDIA_LABELS
from joop.models import Message
from joop.voice import STORED_PREFIX

UNSEEN = "ты это не видишь"


def _said(text: str) -> str:
    return build_history([Message(business_id=1, conversation_id=1, role="customer", text=text)])[0]["content"]


@pytest.mark.parametrize("text", ["[Срочно] Сколько стоит чистка?", "[вопрос] Есть ли парковка?", "[2 шт] футболки с логотипом",
                                  "[Важно!] Перенесите запись", "[фото]в профиле, сколько стоит такой торт?"])
def test_typed_brackets_reach_the_model_as_typed(text):
    assert _said(text) == text


@pytest.mark.parametrize("label", sorted({*MEDIA_LABELS.values(), *WA_MEDIA_LABELS.values(), *IG_MEDIA_LABELS.values(), "вложение"}))
def test_every_channel_label_is_an_attachment(label):
    said = _said(f"[{label}] вот так хочу")
    assert said.startswith(f"(клиент прислал: {label}; {UNSEEN}") and said.endswith("вот так хочу")
    assert UNSEEN in _said(f"[{label}]")


def test_a_heard_voice_message_is_words():
    assert UNSEEN not in _said(STORED_PREFIX + "Сколько стоит чистка?")
