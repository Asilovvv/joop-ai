"""Print, souvenirs and gifts to order (joop/niches/customgoods): a mug or a T-shirt with a photo is an order the code
prices, with what to print in its comment; a run with a company's logo is a request the manager prices."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Business, Lead, Order, OrderLine, Service
from joop.niches import get_pack, picker_packs
from joop.presets import create_business
from joop.web.app import MORE, create_app, nav_for, nav_groups, nav_more
from joop.web.menu import action_label, people_title

from .conftest import NOW_UTC, FakeLLM
from .test_web import csrf_of

MUG, TEE, PILLOW, MAGNET = "Кружка с фото или надписью", "Футболка с принтом", "Подушка с фото 40×40 см", "Магнит с фото 7×10 см"
THERMO, RUN = "Термокружка с гравировкой", "Футболки с логотипом, тираж от 20 шт."
HOME = "Бишкек, Ахунбаева 120, кв. 4"


def workshop():
    with db.new_session() as s:
        b = create_business(s, slug="print", name="Принт", password="print-pass-1", niche="customgoods", demo=True, now_utc=NOW_UTC)
        b.example_ok = True  # its price list is its own (it equals the example)
        s.commit()
        return b, {r.name: r for r in s.exec(select(Service).where(Service.business_id == b.id)).all()}


def order(lines, mode="pickup", address="", time="", comment=""):
    return AgentReply("Оформила заказ, фото перед печатью посмотрит дизайнер.", order={
        "lines": [{"item_id": item.id, "quantity": qty, "note": note} for item, qty, note in lines], "mode": mode,
        "address": address, "time": time, "name": "Айгуль", "phone": "0555121314", "comment": comment})


def say(business_id, text, llm, ext, chat="p1"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage("telegram", chat, "text", text, "", ext), lambda: llm, NOW_UTC)
        s.commit()
        return out


def test_the_pack_takes_single_items_as_orders_and_runs_as_requests():
    pack = get_pack("customgoods")
    assert picker_packs()["customgoods"].label == "Печать, сувениры и подарки на заказ"
    assert pack.outcomes == {"order", "lead", "handoff"} and pack.order_modes == ("pickup", "delivery")
    assert pack.lead_label == "Заявка на тираж" and "сколько штук" in pack.lead_fields
    assert action_label(pack, "ru") == "Заказать" and people_title(pack, "ky") == "Менеджерлер"
    assert any("в заказ не ставь" in r for r in pack.rules) and any("смотрит дизайнер" in r for r in pack.rules)
    assert pack.examples() == ("Сколько стоит кружка с фото?", "Футболкага сүрөт басып берүү канча турат?")


def test_a_mug_is_an_order_the_code_prices_with_what_to_print_in_it(engine):
    b, items = workshop()
    assert (b.delivery_fee, b.free_delivery_from) == (250, 3000) and not items[THERMO].available
    assert items[RUN].price_value is None  # a run is priced «от» per piece: the manager prices it
    llm = FakeLLM([order([(items[THERMO], 1, "")]),
                   order([(items[MUG], 2, "")], time="пятница", comment="фото мамы, надпись «С днём рождения»"),
                   order([(items[TEE], 1, "M"), (items[TEE], 1, "L"), (items[PILLOW], 1, "")], mode="delivery", address=HOME),
                   order([(items[MAGNET], 3, "")], mode="delivery", address=HOME)])
    assert f"«{THERMO}» сейчас нет в наличии" in say(b.id, "термокружку с именем", llm, "p1").reply
    gift = say(b.id, "две кружки с фото мамы к пятнице", llm, "p2", chat="p2")
    tees = say(b.id, "две футболки M и L и подушку, доставка", llm, "p3", chat="p3")
    magnets = say(b.id, "три магнита, доставка", llm, "p4", chat="p4")
    system = llm.calls[0]["system"]
    assert "Условия заказа: доставка 250 сом; бесплатная доставка от 3000 сом." in system
    assert f"Сейчас нет в наличии (не предлагай): {THERMO}." in system
    with db.new_session() as s:
        mugs, shirts, small = (s.get(Order, out.order_id) for out in (gift, tees, magnets))
        assert (mugs.total, mugs.mode, mugs.wanted_time) == (900, "pickup", "пятница")
        assert mugs.comment == "фото мамы, надпись «С днём рождения»"
        assert (shirts.total, shirts.delivery_fee) == (2 * 1100 + 950, 0)  # from 3 000 the delivery is free
        sizes = s.exec(select(OrderLine.note).where(OrderLine.order_id == shirts.id).order_by(OrderLine.id)).all()
        assert sizes == ["M", "L", ""]
        assert (small.total, small.delivery_fee) == (3 * 150 + 250, 250)
    assert gift.reply.endswith("Сумма заказа: 900 сом.")
    assert magnets.reply.endswith("Сумма заказа: 700 сом, включая доставку 250 сом.")


def test_a_run_with_a_logo_is_a_request_with_its_answers(engine):
    b, items = workshop()
    llm = FakeLLM([AgentReply("Записала заявку на тираж, менеджер рассчитает цену и пришлёт макет.", lead={
        "name": "Бакыт", "phone": "0555787980", "details": "40 футболок, логотип в один цвет на груди, к 25 декабря, «Алтын Тоо»"})])
    out = say(b.id, "40 футболок с логотипом к 25 декабря. Бакыт, 0555 787 980", llm, "p1")
    with db.new_session() as s:
        lead = s.get(Lead, out.qualified_lead_id)
        assert lead.summary.startswith("Заявка на тираж") and "логотип в один цвет" in lead.details
    system = llm.calls[0]["system"]
    assert "что нанести (логотип, надпись) и куда" in system and "Позиции с тиражом «от N шт.» в заказ не ставь" in system
    assert f"[{items[RUN].id}] {RUN} (по-кыргызски: Логотиптүү футболкалар, 20 даанадан) — от 650 (за штуку" in system


def test_a_new_workshop_gets_orders_and_a_cart_that_sends_runs_without_a_sum(settings, rt, engine):
    b, _ = workshop()
    keys = {k for _, k, _ in nav_for(b)}
    groups = dict(nav_groups(nav_for(b), nav_more(b)))
    main = {k for title, entries in groups.items() if title != MORE for _, k, _ in entries}
    assert {"orders", "leads", "services", "menu"} <= main
    assert not {"bookings", "slots", "staff", "stays", "jobs"} & keys
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert 'value="customgoods"' in c.get("/signup").text
        c.post("/login", data={"slug": "print", "password": "print-pass-1", "csrf": csrf_of(c.get("/login").text)})
        assert "<h1>Прайс</h1>" in c.get("/panel/services").text
        c.post("/panel/menu", data={"enabled": "1", "chat_url": "", "csrf": csrf_of(c.get("/panel/menu").text)})
        page = c.get("/m/print").text
        assert page.count('class="qty"') == 13  # everything on sale; the thermo mug that is out has no «+»
        # a run goes to the chat by name, without a sum: the AI makes it a request, the manager prices it
        assert f'data-name="{MUG}" data-price="450"' in page and f'data-name="{RUN}" data-price=""' in page
        assert ">Заказать</a>" in page
        assert "Напишите ваш вопрос: цены, наличие, заказ.</div>" in c.get("/c/print").text
