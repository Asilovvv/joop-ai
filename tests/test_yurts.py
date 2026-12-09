"""Yurt camps (joop/niches/yurts): nights in yurts, booked like hotel rooms by the same code, and named as yurts
everywhere: the AI's instructions, the replies the code writes, the panel and the app."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, stays
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Business, Staff, Stay
from joop.niches import _load, get_pack, picker_packs
from joop.presets import create_business
from joop.timeutil import utc_to_local
from joop.web.app import create_app
from joop.web.menu import action_label, people_title
from joop.web.mobile import _stay_kind

from .conftest import NOW_UTC, FakeLLM
from .test_web import csrf_of

TODAY = utc_to_local(NOW_UTC, "Asia/Bishkek").date()


def camp():
    with db.new_session() as s:
        b = create_business(s, slug="sonkul", name="Сон-Куль", password="sonkul-pass-1", niche="yurts", demo=True, now_utc=NOW_UTC)
        b.example_ok = True  # its yurts are its own (they equal the example)
        s.commit()
        return b, {r.name: r.id for r in s.exec(select(Staff).where(Staff.business_id == b.id)).all()}


def stay(yurt_id, guests=4, name="Асель", phone="0555262728"):
    d = TODAY + timedelta(days=20)
    return AgentReply("Забронировала юрту.", stay={"room_id": yurt_id, "check_in": d.isoformat(),
                      "check_out": (d + timedelta(days=2)).isoformat(), "guests": guests, "name": name, "phone": phone})


def say(business_id, text, llm, ext, chat="y1"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage("telegram", chat, "text", text, "", ext), lambda: llm, NOW_UTC)
        s.commit()
        return out


def test_the_pack_books_yurts_by_the_night_and_says_so():
    pack = get_pack("yurts")
    assert picker_packs()["yurts"].label == "Юрточные лагеря и турбазы"
    assert pack.outcomes == {"stay", "lead", "handoff"} and pack.party_size and not pack.by_day and not pack.rental
    assert (pack.stay_kind, pack.stay_noun, _stay_kind(pack)) == ("yurt", "юрт", "yurt")
    assert pack.lead_label == "Заявка на групповой заезд" and "нужен ли трансфер" in pack.lead_fields
    assert action_label(pack, "ru") == "Забронировать" and people_title(pack, "ky") == "Боз үйлөр"
    for niche, kind, noun in (("hotel", "room", "номеров"), ("banquet", "hall", "залов"), ("carrental", "car", "машин")):
        assert (get_pack(niche).stay_kind, get_pack(niche).stay_noun, _stay_kind(get_pack(niche))) == (kind, noun, kind)


def test_yurt_words_need_stays_by_the_night(tmp_path, monkeypatch):
    import joop.niches as niches

    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "pack.yaml").write_text("label: X\nwho: x\noutcomes: [stay]\nstay_by: day\nstay_words: yurt\n", encoding="utf-8")
    monkeypatch.setattr(niches, "PACKS_DIR", tmp_path)
    with pytest.raises(ValueError, match="stay_words"):
        _load("x")


def test_the_ai_and_the_code_speak_of_yurts_and_never_give_the_last_one_twice(engine):
    b, yurts = camp()
    family = yurts["Семейная юрта"]
    llm = FakeLLM([stay(family, guests=7), stay(family), stay(family, name="Тилек", phone="0700272829"),
                   stay(family, name="Айбек", phone="0700111222"), stay(family, name="Жамиля", phone="0700333444")])
    big = say(b.id, "Семейная юрта, нас семеро. Асель, 0555 262 728", llm, "y1")
    assert big.stay_id is None and "«Семейная юрта» рассчитана на 5 гостей." in big.reply
    system = llm.calls[0]["system"]
    assert "Юрты (номер в квадратных скобках — room_id" in system and "юрт такого типа: 3" in system
    assert "Бронь юрты: узнай даты заезда и выезда" in system and "номер юрты из списка юрт" in system
    assert "Бронь номера" not in system and "Номера (" not in system
    first = say(b.id, "Тогда вчетвером", llm, "y2")
    assert first.stay_id and any("Новая бронь юрты через ИИ" in n for n in first.admin_notes)
    assert say(b.id, "Семейная, Тилек 0700 272 829", llm, "y3", chat="y2").stay_id
    assert say(b.id, "Семейная, Айбек 0700 111 222", llm, "y4", chat="y3").stay_id
    full = say(b.id, "Семейная, Жамиля 0700 333 444", llm, "y5", chat="y4")
    assert full.stay_id is None and "«Семейная юрта» уже занята" in full.reply
    assert "свободных юрт нет" in full.reply  # the yurts for two are free, but four guests do not fit in one
    with db.new_session() as s:
        assert len(s.exec(select(Stay).where(Stay.business_id == b.id)).all()) == 3


def test_the_panel_names_yurts(settings, rt, engine):
    camp()
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert 'value="yurts"' in c.get("/signup").text
        c.post("/login", data={"slug": "sonkul", "password": "sonkul-pass-1", "csrf": csrf_of(c.get("/login").text)})
        menu = c.get("/panel").text
        assert ">Брони юрт</span>" in menu and "Брони номеров" not in menu
        page = c.get("/panel/stays").text
        assert "<h1>Брони юрт</h1>" in page and "<th>Юрта</th>" in page and "Правила те же, что у ИИ: свободная юрта на все ночи" in page and "номер" not in page.split("<h1>")[1].split("</section>")[0]
        assert "Каждая строка — тип юрты" in c.get("/panel/staff").text
        c.post("/panel/menu", data={"enabled": "1", "chat_url": "", "csrf": csrf_of(c.get("/panel/menu").text)})
        assert ">Забронировать</a>" in c.get("/m/sonkul").text
        assert "Напишите ваш вопрос: цены, свободные даты, бронь.</div>" in c.get("/c/sonkul").text
