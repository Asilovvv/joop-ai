"""The question for a name and a phone says what is being done (review of 16 Dec, outside the reviewed PRs).

Every sphere was told «Чтобы записать вас, напишите имя и номер телефона»: a hotel booking a room, a café reserving a
table, a repair shop taking a request, a cargo company passing a quote request to its manager. A salon still records a visit;
an order keeps its own «Чтобы оформить заказ»."""

from sqlmodel import select

from joop import db
from joop.agent.engine import ASK_CONTACTS_REPLY, ASK_REQUEST_CONTACTS, ASK_RESERVE_CONTACTS
from joop.agent.llm import AgentReply
from joop.models import Slot, Staff

from .conftest import FakeLLM
from .test_niches import make, say
from .test_stays import hotel, stay
from .test_stays import say as say_hotel


def test_a_room_and_a_table_are_reserved_a_request_is_passed_on_a_visit_is_recorded(engine):
    b, rooms = hotel()
    out = say_hotel(b.id, "Номер на троих", FakeLLM([stay(rooms["Семейный номер"].id, guests=3, name="Клиент")]), "h1", chat="h1")
    assert out.reply == ASK_RESERVE_CONTACTS and out.stay_id is None

    cafe = make("restaurant")
    with db.new_session() as s:
        table = s.exec(select(Slot).join(Staff).where(Staff.business_id == cafe.id, Staff.name == "Стол 1")
                       .order_by(Slot.start)).first()
    no_phone = {"slot_id": table.id, "name": "Айбек", "phone": "", "service": "ужин", "preferred_time": "", "party_size": 2}
    assert say(cafe, "Столик на двоих", FakeLLM([AgentReply("Забронировала.", booking=no_phone)]), "c1").reply == ASK_RESERVE_CONTACTS

    repair = make("repair")  # a request without a time: the master calls back
    call = {"slot_id": None, "name": "Айбек", "phone": "", "service": "ремонт стиральной машины", "preferred_time": "завтра"}
    assert say(repair, "Стиралка не сливает воду", FakeLLM([AgentReply("Передала.", booking=call)]), "r1").reply == ASK_REQUEST_CONTACTS

    cargo = make("cargo")
    quote = {"name": "Эрлан", "phone": "", "details": "Бишкек — Ош; мебель; 1,5 т"}
    out = say(cargo, "Мебель в Ош, Эрлан", FakeLLM([AgentReply("Записала заявку.", lead=quote)]), "g1")
    assert out.reply == ASK_REQUEST_CONTACTS and not out.qualified_lead_id

    salon = make("beauty")
    visit = {"slot_id": None, "name": "Айгуль", "phone": "", "service": "маникюр", "preferred_time": "завтра"}
    assert say(salon, "Маникюр завтра", FakeLLM([AgentReply("Записала.", booking=visit)]), "s1").reply == ASK_CONTACTS_REPLY
