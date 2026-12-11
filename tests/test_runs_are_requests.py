"""Independent review of 11 Dec (PR #397), finding 6: «Позиции с тиражом в заказ не ставь» was only a line of the
prompt. When the model put «Футболки с логотипом, тираж от 20 шт.» in an order, the code took it at any quantity
with «сумму уточнить», and the customer read «Ваш заказ: 2 × Футболки с логотипом, тираж от 20 шт.». Now the code
keeps a run out of orders where the niche takes requests, and holds every order to the run its item's name sets."""

from sqlmodel import select

from joop import db
from joop.agent.engine import min_run
from joop.models import Order, Service

from .conftest import FakeLLM
from .test_customgoods import MUG, RUN, order, say, workshop


def test_a_run_is_not_an_order_whatever_the_model_sends(engine):
    b, items = workshop()
    out = say(b.id, "2 футболки с логотипом и кружку", FakeLLM([order([(items[RUN], 2, ""), (items[MUG], 1, "")])]), "r1")
    assert out.order_id is None
    assert f"«{RUN}» — это тираж, его цену рассчитает менеджер." in out.reply
    assert "передам заявку" in out.reply and "Остальное могу оформить отдельным заказом." in out.reply
    out = say(b.id, "30 футболок с логотипом", FakeLLM([order([(items[RUN], 30, "")])]), "r2", chat="p2")
    assert out.order_id is None and "Остальное" not in out.reply
    with db.new_session() as s:
        assert s.exec(select(Order)).all() == []


def test_a_mug_alone_is_still_an_order(engine):
    b, items = workshop()
    out = say(b.id, "Кружку с фото", FakeLLM([order([(items[MUG], 1, "")])]), "r3")
    assert out.order_id is not None


def test_a_run_in_a_shop_without_requests_holds_its_minimum(engine):
    b, items = workshop()
    with db.new_session() as s:  # an order-only shop selling a priced run: fewer than the run is refused, the run is fine
        from joop.models import Business
        shop = s.get(Business, b.id)
        shop.niche = "shop"
        item = s.get(Service, items[RUN].id)
        item.price, item.price_value = "650", 650
        s.commit()
    out = say(b.id, "2 футболки с логотипом", FakeLLM([order([(items[RUN], 2, "")])]), "r4")
    assert out.order_id is None and f"«{RUN}» — не меньше 20 шт." in out.reply
    out = say(b.id, "20 футболок с логотипом", FakeLLM([order([(items[RUN], 20, "")])]), "r5", chat="p5")
    assert out.order_id is not None


def test_the_run_is_read_from_the_name():
    class Item:
        def __init__(self, name):
            self.name = name
    assert [min_run(Item(n)) for n in (RUN, "Ручки с логотипом, тираж от 100 шт.", "Партия от 50 штук", MUG,
                                         "Скидка от 10 шт.", "Вода 19 л")] == [20, 100, 50, 0, 0, 0]
