"""A customer's photo, video or file (found walking the print and souvenirs niche, 9 Dec 2026).

«Сделайте кружку с этим фото к пятнице» sent as a photo's caption got «Я пока понимаю только текстовые сообщения…
помогу с записью»: the model never read the words, and a print shop, a taxi or a hotel was offered «запись». Now the
AI answers the words and is told it cannot see the photo, a person is asked to look at it, and an attachment without
words is answered in the words of what this business's customers come for."""

from sqlmodel import select

from joop import db
from joop.agent.engine import OLD_TEXT_ONLY_REPLY, TEXT_ONLY_REPLIES, TEXT_ONLY_REPLY, handle_incoming, text_only_reply
from joop.agent.llm import AgentReply
from joop.agent.prompt import build_history
from joop.channels.base import IncomingMessage
from joop.models import Business, Lead, Message, Order, Service
from joop.presets import create_business

from .conftest import NOW_UTC, FakeLLM

MUG = "Кружка с фото или надписью"


def make(slug, niche):
    with db.new_session() as s:
        b = create_business(s, slug=slug, name=slug, password=f"{slug}-pass-1", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        return b.id


def send(business_id, llm, caption="", label="фото", chat="p1"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id),
                              IncomingMessage("telegram", chat, "media", caption, "Айгуль", f"m-{chat}", label), lambda: llm, NOW_UTC)
        s.commit()
        return out


def test_the_ai_answers_the_words_of_a_photo_and_a_person_looks_at_the_photo(engine):
    shop = make("print", "customgoods")
    with db.new_session() as s:
        mug = s.exec(select(Service).where(Service.business_id == shop, Service.name == MUG)).one()
    llm = FakeLLM([AgentReply("Оформила кружку к пятнице, фото перед печатью посмотрит дизайнер.", order={
        "lines": [{"item_id": mug.id, "quantity": 1, "note": ""}], "mode": "pickup", "address": "", "time": "пятница",
        "name": "Айгуль", "phone": "0555121314", "comment": "фото в чате"})])
    out = send(shop, llm, "Сделайте кружку с этим фото к пятнице, заберу сама. Айгуль, 0555 121 314")
    assert llm.calls[0]["messages"][-1]["content"] == (
        "(клиент прислал: фото; ты это не видишь, его посмотрит сотрудник) "
        "Сделайте кружку с этим фото к пятнице, заберу сама. Айгуль, 0555 121 314")
    assert out.reply.startswith("Оформила кружку к пятнице") and out.reply.endswith("Сумма заказа: 450 сом.")
    assert "Клиент прислал фото с подписью. ИИ ответил на подпись, а фото не видит: посмотрите в диалоге." in out.admin_notes[0]
    assert out.admin_notes[1].startswith("Новый заказ #")  # the order the words asked for, as from a text message
    with db.new_session() as s:
        assert s.get(Order, out.order_id).wanted_time == "пятница"
        assert s.get(Lead, out.lead_id).kind == "media"
        stored = s.exec(select(Message.text).where(Message.business_id == shop, Message.role == "customer")).one()
        assert stored == "[фото] Сделайте кружку с этим фото к пятнице, заберу сама. Айгуль, 0555 121 314"  # the panel's label


def test_an_attachment_without_words_is_answered_in_the_niches_words(engine):
    llm = FakeLLM()
    replies = {niche: send(make(niche, niche), llm).reply for niche in ("customgoods", "taxi", "yurts", "dental")}
    assert llm.calls == []  # nothing for the model to read
    assert replies["customgoods"] == text_only_reply("order") and "помогу с заказом." in replies["customgoods"]
    assert "буйрутма берүүгө жардам берем" in replies["customgoods"]
    assert replies["taxi"] == text_only_reply("request") and "помогу с заявкой." in replies["taxi"]
    assert replies["yurts"] == text_only_reply("stay") and "помогу с бронью." in replies["yurts"]
    assert replies["dental"] == TEXT_ONLY_REPLY and "помогу с записью." in TEXT_ONLY_REPLY
    assert all("передал сотруднику" in r for r in replies.values()) and len(TEXT_ONLY_REPLIES) == 4
    assert OLD_TEXT_ONLY_REPLY not in TEXT_ONLY_REPLIES


def test_the_model_reads_a_voice_transcript_and_is_told_of_what_it_cannot_see():
    rows = [Message(business_id=1, conversation_id=1, role="customer", text=t)
            for t in ("[голосовое] Здравствуйте, сколько стоит худи?", "[фото]", "[видео] вот так хочу")]
    content = build_history(rows)[0]["content"].split("\n")
    assert content == ["[голосовое] Здравствуйте, сколько стоит худи?",
                       "(клиент прислал: фото; ты это не видишь, его посмотрит сотрудник)",
                       "(клиент прислал: видео; ты это не видишь, его посмотрит сотрудник) вот так хочу"]
