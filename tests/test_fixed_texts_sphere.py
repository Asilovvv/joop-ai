"""Fixed texts in the sphere's words (a sweep of 16 Dec over the engine's own texts, after the review found
«Чтобы записать вас» sent to every sphere).

- Telegram's /start greeted a café, a shop, a hotel or a taxi with «Напишите, что беспокоит или на какую услугу хотите
  записаться» (a clinic's question). Each sphere now asks what it gives; a clinic keeps its question.
- An owner linking their chat for notifications in a shop or a hotel was told «уведомления о новых записях и заявках».
- «Извините, это время уже занято … подберёт запись» reached a café's table; «подберёт другое» suits every sphere.
- Altegio keeps a clinic's schedule too: «в системе салона» → «в системе записи».
- A café's staff got «Новая запись через ИИ» and «Заявка на запись» for a table: «бронь»."""

from sqlmodel import select

from joop import db
from joop.agent.engine import DEFAULT_GREETING, EXTERNAL_DOWN_REPLY, default_greeting, handle_incoming
from joop.channels.base import IncomingMessage
from joop.models import Business
from joop.niches import get_pack
from joop.presets import create_business

from .conftest import NOW_UTC, FakeLLM


def _company(niche: str) -> Business:
    with db.new_session() as s:
        b = create_business(s, slug=f"f-{niche}", name="Тест", password="pass-12345", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        return s.exec(select(Business).where(Business.id == b.id)).one()


def _say(b: Business, text: str, chat: str = "1001", kind: str = "text"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, b.id), IncomingMessage("telegram", chat, kind, text, "Айбек", f"tg:{chat}:{text}"),
                              lambda: FakeLLM([]), NOW_UTC)
        s.commit()
        return out


def test_start_asks_what_the_sphere_gives_and_a_clinic_keeps_its_question(engine):
    asks = {
        "dental": "Напишите, что беспокоит или на какую услугу хотите записаться, — подберу удобное время.",
        "beauty": "Напишите, на какую услугу хотите записаться, — подберу удобное время.",
        "water": "Напишите, что хотите заказать, — подскажу цены и оформлю заказ.",
        "leisure": "Напишите, на какой день и сколько вас будет, — подберу свободное время.",
        "hotel": "Напишите даты и сколько вас будет, — подберу свободные варианты.",
        "banquet": "Напишите дату и сколько будет гостей, — подберу свободный зал.",
        "carrental": "Напишите даты, когда нужна машина, — подберу свободную.",
        "repair": "Напишите, что нужно, — подскажу цену и передам заявку.",
    }
    for niche, ask in asks.items():
        greeting = default_greeting(get_pack(niche)).format(name="Тест")
        assert greeting.endswith(ask) and "ИИ-помощник «Тест»" in greeting, niche
    assert default_greeting(get_pack("dental")) == DEFAULT_GREETING
    hotel = _company("hotel")
    assert _say(hotel, "/start", kind="command").reply.endswith(asks["hotel"])
    with db.new_session() as s:
        own = s.get(Business, hotel.id)
        own.greeting = "Саламатсызбы! {name} — ваш отель."
        s.add(own)
        s.commit()
    assert _say(hotel, "/start", chat="1002", kind="command").reply == "Саламатсызбы! Тест — ваш отель."  # the owner's own


def test_the_owner_is_told_which_notifications_will_come(engine):
    for niche, words in (("water", "о новых заказах и заявках"), ("hotel", "о новых бронях и заявках"),
                         ("beauty", "о новых записях и заявках")):
        b = _company(niche)
        out = _say(b, f"/admin {b.admin_link_code}", chat="-5001", kind="command")
        assert out.reply == f"Готово. Сюда будут приходить уведомления {words}.", niche


def test_neutral_texts_for_a_taken_time_and_altegio():
    assert "в системе записи" in EXTERNAL_DOWN_REPLY and "салона" not in EXTERNAL_DOWN_REPLY


def test_a_cafes_staff_get_a_reservation_not_a_visit(engine):
    from joop.agent.llm import AgentReply
    from joop.models import Lead, Slot, Staff

    from .test_niches import make, say

    cafe = make("restaurant")
    with db.new_session() as s:
        table = s.exec(select(Slot).join(Staff).where(Staff.business_id == cafe.id, Staff.name == "Стол 1")
                       .order_by(Slot.start)).first()
    booking = {"slot_id": table.id, "name": "Айбек", "phone": "0555123456", "service": "ужин", "preferred_time": "",
               "party_size": 2}
    out = say(cafe, "Столик на двоих, Айбек 0555123456", FakeLLM([AgentReply("Забронировала.", booking=booking)]), "c1")
    assert out.booking_id and out.admin_notes and out.admin_notes[0].startswith("Новая бронь через ИИ")
    wish = {"slot_id": None, "name": "Айгуль", "phone": "0700111222", "service": "банкет", "preferred_time": "суббота вечер"}
    out = say(cafe, "Хотим банкет в субботу, Айгуль 0700111222", FakeLLM([AgentReply("Передала.", booking=wish)]), "c2")
    with db.new_session() as s:
        assert s.get(Lead, out.request_id).summary.startswith("Заявка на бронь: банкет")
