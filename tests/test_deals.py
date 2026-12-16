"""«Сделки»: a board of stages for sales that take weeks and a manager (joop/deals.py, joop/web/deals.py).

The rules live in one module and are checked by code: a stage of the business's own board, closing and reopening,
sums by currency, no deal from a test chat, a board that keeps an open, a won and a lost stage. The panel shows the
section to the niches that sell this way and keeps the stages' settings for the owner."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, deals
from joop.models import Business, Conversation, Deal, DealEvent, DealPipeline, DealStage, Lead, PanelUser
from joop.presets import create_business
from joop.security import hash_password
from joop.stats import TEST_CHANNEL
from joop.web.app import _login_fails, create_app, nav_for

from .conftest import NOW_UTC
from .test_web import csrf_of


def nb(money: str) -> str:
    """A sum as the panel writes it: no-break spaces inside, so a narrow column never splits it."""
    return money.replace(" ", "\u00a0")


def agency(slug="dom", niche="realty") -> Business:
    with db.new_session() as s:
        b = create_business(s, slug=slug, name="Дом", password="dom-pass-123", niche=niche, demo=True, now_utc=NOW_UTC)
        s.commit()
        return b


def board_of(b):
    with db.new_session() as s:
        board = deals.pipeline_of(s, b)
        s.commit()
        return board, {st.name: st for st in deals.stages(s, board)}


def new_deal(b, **kw) -> Deal:
    with db.new_session() as s:
        stage = kw.pop("stage", None)
        deal = deals.create(s, s.get(Business, b.id), who="Владелец", now_utc=kw.pop("now_utc", NOW_UTC),
                            stage=s.get(DealStage, stage.id) if stage else None, **kw)
        s.commit()
        s.refresh(deal)
        return deal


def move(b, deal, stage, **kw):
    with db.new_session() as s:
        event = deals.move(s, s.get(Business, b.id), s.get(Deal, deal.id), s.get(DealStage, stage.id), who="Айгерим",
                           now_utc=kw.pop("now_utc", NOW_UTC), **kw)
        s.commit()
        return (event.kind, event.text) if event else None, s.get(Deal, deal.id)


# --- the rules ------------------------------------------------------------------------------------------


def test_a_board_is_made_on_first_use_and_keeps_every_kind_of_stage(engine):
    b = agency()
    board, by_name = board_of(b)
    assert list(by_name) == ["Новая", "В работе", "Предложение", "Переговоры", "Успешно", "Отказ"]
    assert [st.kind for st in by_name.values()] == ["open"] * 4 + ["won", "lost"]
    with db.new_session() as s:  # a board that lost its «won» stage (an old database, a hand edit) gets one back
        s.delete(s.get(DealStage, by_name["Успешно"].id))
        s.commit()
    again, by_name = board_of(b)
    assert again.id == board.id and sorted(st.kind for st in by_name.values()).count("won") == 1
    with db.new_session() as s:
        assert len(s.exec(select(DealPipeline).where(DealPipeline.business_id == b.id)).all()) == 1


def test_a_deal_starts_in_an_open_stage_with_a_name_and_a_checked_sum(engine):
    b = agency()
    _board, st = board_of(b)
    deal = new_deal(b, title="  2-комнатная на Джале  ", amount=deals.parse_amount("78 000 $"), currency="USD",
                    customer_name="Айгуль", customer_phone="0555 121 212")
    assert (deal.title, deal.amount, deal.currency, deal.stage_id) == ("2-комнатная на Джале", 78000, "USD", st["Новая"].id)
    assert new_deal(b, title="", customer_name="Бакыт").title == "Бакыт"  # no title: the customer names it
    for bad in ({"title": ""}, {"title": "X", "stage": st["Успешно"]}, {"title": "X", "currency": "XYZ"}):
        with pytest.raises(deals.DealError):
            new_deal(b, **bad)
    assert deals.parse_amount("150 000") == 150000 and deals.parse_amount("") is None and deals.parse_amount("12 000 сом") == 12000
    for bad in ("1,5 млн", "-5", "10000000000000"):
        with pytest.raises(deals.DealError):
            deals.parse_amount(bad)
    with db.new_session() as s:
        assert [e.text for e in s.exec(select(DealEvent).where(DealEvent.deal_id == deal.id))] == ["Создана в этапе «Новая»"]


def test_won_and_lost_close_a_deal_and_back_to_work_opens_it(engine):
    b = agency()
    _board, st = board_of(b)
    deal = new_deal(b, title="Дом в Кок-Жаре", amount=180000, currency="USD")
    assert move(b, deal, st["Предложение"])[0] == ("moved", "«Новая» → «Предложение»")
    (kind, text), saved = move(b, deal, st["Успешно"], now_utc=NOW_UTC + timedelta(hours=1))
    assert kind == "won" and saved.closed_at == NOW_UTC + timedelta(hours=1)
    (kind, text), saved = move(b, deal, st["В работе"])
    assert kind == "reopened" and saved.closed_at is None and "Снова в работе" in text
    (kind, text), saved = move(b, deal, st["Отказ"], lost_reason="купили у застройщика")
    assert kind == "lost" and saved.lost_reason == "купили у застройщика" and text.endswith("Причина: купили у застройщика")
    (kind, _), saved = move(b, deal, st["Новая"])
    assert kind == "reopened" and saved.lost_reason == "" and saved.closed_at is None


def test_a_stage_of_another_board_or_business_is_refused(engine):
    b, other = agency(), agency("dom2")
    _board, st = board_of(b)
    _other_board, theirs = board_of(other)
    deal = new_deal(b, title="Квартира")
    with pytest.raises(LookupError):  # another business's stage: the web layer answers 404 before this
        move(b, deal, theirs["В работе"])
    with db.new_session() as s:  # a second board of the same business: its stages do not take this board's deals
        second = DealPipeline(business_id=b.id, name="Аренда")
        s.add(second)
        s.flush()
        stray = DealStage(business_id=b.id, pipeline_id=second.id, name="Показ")
        s.add(stray)
        s.commit()
        s.refresh(stray)
    with pytest.raises(deals.DealError):
        move(b, deal, stray)
    with db.new_session() as s:
        assert s.get(Deal, deal.id).stage_id == st["Новая"].id


def test_a_dropped_card_takes_its_place_in_the_column(engine):
    b = agency()
    _board, st = board_of(b)
    first, second, third = (new_deal(b, title=t, stage=st["В работе"]) for t in ("А", "Б", "В"))

    def order():
        with db.new_session() as s:
            return [d.title for c in deals.board(s, b, NOW_UTC)[1] if c.stage.id == st["В работе"].id for d in c.deals]

    assert order() == ["В", "Б", "А"]  # the newest on top
    move(b, first, st["В работе"], position=0)
    assert order() == ["А", "В", "Б"]
    moving = new_deal(b, title="Г")
    move(b, moving, st["В работе"], position=2)
    assert order() == ["А", "В", "Г", "Б"]


def test_sums_are_counted_per_currency_and_deals_without_a_sum_are_told_apart(engine):
    b = agency()
    _board, st = board_of(b)
    for amount, currency in ((78000, "USD"), (95000, "USD"), (1500000, "KGS"), (None, "KGS")):
        new_deal(b, title="Объект", amount=amount, currency=currency, stage=st["Переговоры"])
    with db.new_session() as s:
        col = next(c for c in deals.board(s, b, NOW_UTC)[1] if c.stage.id == st["Переговоры"].id)
        assert (col.count, col.totals, col.no_amount) == (4, [("KGS", 1500000), ("USD", 173000)], 1)
        assert deals.money_line(col.totals) == nb("1 500 000 сом") + " · " + nb("173 000 $")


def test_the_month_is_the_business_s_own_month(engine):
    """Won at 23:30 on 31 October in Bishkek is October; at 00:30 on 1 November it is November (UTC says both are 31.10)."""
    b = agency()
    _board, st = board_of(b)
    late, early = new_deal(b, title="Октябрь", amount=100), new_deal(b, title="Ноябрь", amount=200)
    move(b, late, st["Успешно"], now_utc=datetime(2026, 10, 31, 17, 30))
    move(b, early, st["Успешно"], now_utc=datetime(2026, 10, 31, 18, 30))
    with db.new_session() as s:
        summary = deals.summary(s, b, NOW_UTC)
    assert (summary.won_count, summary.won_totals, summary.open_count) == (1, [("KGS", 200)], 0)


def test_old_closed_deals_leave_the_board_but_not_the_database(engine):
    b = agency()
    _board, st = board_of(b)
    old = new_deal(b, title="Прошлый год", now_utc=NOW_UTC - timedelta(days=90))
    move(b, old, st["Успешно"], now_utc=NOW_UTC - timedelta(days=60))
    with db.new_session() as s:
        won = next(c for c in deals.board(s, b, NOW_UTC)[1] if c.stage.kind == "won")
        assert (won.count, won.hidden) == (0, 1)
        won = next(c for c in deals.board(s, b, NOW_UTC, everything=True)[1] if c.stage.kind == "won")
        assert won.count == 1


def test_a_request_becomes_one_deal_and_a_test_chat_never_does(engine):
    b = agency()
    with db.new_session() as s:
        real = Conversation(business_id=b.id, channel="telegram", chat_id="501")
        test = Conversation(business_id=b.id, channel="telegram", chat_id="502", staff_test=True)
        s.add(real)
        s.add(test)
        s.flush()
        lead = Lead(business_id=b.id, conversation_id=real.id, kind="lead", summary="Подбор 2-комнатной", details="Бюджет: 60 000 $",
                    customer_name="Айгуль", customer_phone="0555 121 212", channel="telegram")
        staff = Lead(business_id=b.id, conversation_id=test.id, kind="lead", summary="Проверка", channel="telegram")
        console = Lead(business_id=b.id, kind="request", summary="Тест", channel=TEST_CHANNEL)
        for row in (lead, staff, console):
            s.add(row)
        s.commit()
        made, new = deals.from_lead(s, s.get(Business, b.id), lead, who="Айгерим", now_utc=NOW_UTC)
        s.commit()
        assert new and (made.title, made.customer_name, made.description, made.conversation_id) == \
            ("Подбор 2-комнатной", "Айгуль", "Бюджет: 60 000 $", real.id)
        again, new = deals.from_lead(s, s.get(Business, b.id), lead, who="Айгерим", now_utc=NOW_UTC)
        assert again.id == made.id and not new
        for row in (staff, console):
            with pytest.raises(deals.DealError, match="тестового чата"):
                deals.from_lead(s, s.get(Business, b.id), row, who="Айгерим", now_utc=NOW_UTC)
        assert len(s.exec(select(Deal).where(Deal.business_id == b.id)).all()) == 1


def test_stages_are_added_renamed_moved_and_deleted_within_the_rules(engine):
    b = agency()
    _board, st = board_of(b)
    with db.new_session() as s:
        biz = s.get(Business, b.id)
        shown = deals.add_stage(s, biz, "Показ")
        s.commit()
        names = [x.name for x in deals.stages(s, deals.pipeline_of(s, biz))]
        assert names[-3:] == ["Показ", "Успешно", "Отказ"]  # before the closing ones
        assert deals.shift_stage(s, biz, shown, -1) and not deals.shift_stage(s, biz, s.get(DealStage, st["Успешно"].id), -1)
        s.commit()
        assert [x.name for x in deals.stages(s, deals.pipeline_of(s, biz))][3:5] == ["Показ", "Переговоры"]
        deals.rename_stage(s, biz, shown, "  Показ объекта ")
        with pytest.raises(deals.DealError):
            deals.rename_stage(s, biz, shown, "   ")
        s.commit()
        assert s.get(DealStage, shown.id).name == "Показ объекта"
    held = new_deal(b, title="Квартира", stage=st["В работе"])
    with db.new_session() as s:
        biz = s.get(Business, b.id)
        with pytest.raises(deals.DealError, match="Перенесите"):
            deals.delete_stage(s, biz, s.get(DealStage, st["В работе"].id))
        with pytest.raises(deals.DealError, match="хотя бы один"):
            deals.delete_stage(s, biz, s.get(DealStage, st["Отказ"].id))
        deals.delete_stage(s, biz, s.get(DealStage, st["Переговоры"].id))
        s.commit()
        assert s.get(DealStage, st["Переговоры"].id) is None and s.get(Deal, held.id) is not None
        for i in range(deals.MAX_STAGES):
            try:
                deals.add_stage(s, biz, f"Этап {i}")
            except deals.DealError:
                break
        assert len(deals.stages(s, deals.pipeline_of(s, biz))) == deals.MAX_STAGES


# --- the panel ------------------------------------------------------------------------------------------


@pytest.fixture
def client(settings, rt, engine):
    _login_fails.clear()
    b = agency()
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "dom", "password": "dom-pass-123", "csrf": csrf_of(c.get("/login").text)})
        c.business = b
        yield c
    _login_fails.clear()


def test_the_section_is_for_niches_that_sell_this_way(engine):
    class Of:
        def __init__(self, niche):
            self.niche = niche

    keys = lambda niche: {k for _, k, _ in nav_for(Of(niche))}  # noqa: E731
    assert all("deals" in keys(n) for n in ("realty", "wholesale", "renovation", "furniture", "events", "banquet", "legal"))
    assert not any("deals" in keys(n) for n in ("dental", "beauty", "clinic", "restaurant", "carwash"))


def test_a_clinic_has_no_board(settings, rt, business):
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "aktish", "password": "secret-pass", "csrf": csrf_of(c.get("/login").text)})
        assert c.get("/panel/deals").status_code == 404 and 'href="/panel/deals"' not in c.get("/panel").text


def test_the_owner_adds_moves_and_closes_a_deal_on_the_board(client):
    page = client.get("/panel/deals")
    assert page.status_code == 200 and 'href="/panel/deals"' in page.text and "Новая сделка" in page.text
    token = csrf_of(page.text)
    _board, st = board_of(client.business)
    r = client.post("/panel/deals", data={"csrf": token, "title": "Дом в Кок-Жаре", "amount": "180 000", "currency": "USD",
                                          "customer_name": "Бакыт", "customer_phone": "0700 111 222", "stage_id": str(st["В работе"].id)})
    assert r.status_code == 200 and "Сделка «Дом в Кок-Жаре» добавлена." in r.text and nb("180 000 $") in r.text
    with db.new_session() as s:
        deal = s.exec(select(Deal).where(Deal.business_id == client.business.id)).one()
    moved = client.post(f"/panel/deals/{deal.id}/move", data={"csrf": token, "stage_id": str(st["Переговоры"].id), "position": "0"},
                        headers={"Accept": "application/json"})
    assert moved.status_code == 200
    columns = {c["id"]: c for c in moved.json()["columns"]}
    assert columns[st["Переговоры"].id]["count"] == 1 and columns[st["Переговоры"].id]["sum"] == nb("180 000 $")
    assert columns[st["В работе"].id]["count"] == 0
    r = client.post(f"/panel/deals/{deal.id}/move", data={"csrf": token, "stage_id": str(st["Успешно"].id), "to": "deal"})
    assert r.url.path == f"/panel/deals/{deal.id}" and "Успешно: «Переговоры» → «Успешно»" in r.text
    assert "1</b><span>успешно в этом месяце на " + nb("180 000 $") in client.get("/panel/deals").text
    bad = client.post("/panel/deals", data={"csrf": token, "title": "Квартира", "amount": "полтора миллиона"})
    assert "Сумма — целое число" in bad.text


def test_the_deal_page_edits_notes_and_keeps_history(client):
    token = csrf_of(client.get("/panel/deals").text)
    deal = new_deal(client.business, title="Офис 120 м²", amount=500000)
    r = client.post(f"/panel/deals/{deal.id}", data={"csrf": token, "title": "Офис 120 м², Ала-Тоо", "amount": "550000", "currency": "KGS",
                                                     "customer_name": "ОсОО «Пример»", "customer_phone": "", "description": "Аренда на год"})
    assert "Сохранено." in r.text
    client.post(f"/panel/deals/{deal.id}/note", data={"csrf": token, "text": "Показ в пятницу в 15:00"})
    page = client.get(f"/panel/deals/{deal.id}").text
    assert f"Сумма: {nb('500 000 сом')} → {nb('550 000 сом')}" in page and "Показ в пятницу в 15:00" in page and "Создана в этапе «Новая»" in page
    assert "04.11.2026 23:14" in page and "17:14" not in page  # the business's time (Bishkek), never the server's UTC


def test_a_request_goes_to_the_board_with_one_click(client):
    with db.new_session() as s:
        conv = Conversation(business_id=client.business.id, channel="whatsapp", chat_id="996555121212")
        s.add(conv)
        s.flush()
        lead = Lead(business_id=client.business.id, conversation_id=conv.id, kind="lead", summary="Подбор 3-комнатной",
                    customer_name="Айгуль", customer_phone="0555 121 212", channel="whatsapp")
        test = Lead(business_id=client.business.id, kind="request", summary="Проверка", channel=TEST_CHANNEL)
        s.add(lead)
        s.add(test)
        s.commit()
        s.refresh(lead)
        s.refresh(test)
    leads = client.get("/panel/leads").text
    assert f'action="/panel/deals/from-lead/{lead.id}"' in leads and f'action="/panel/deals/from-lead/{test.id}"' not in leads
    r = client.post(f"/panel/deals/from-lead/{lead.id}", data={"csrf": csrf_of(leads)})
    with db.new_session() as s:
        deal = s.exec(select(Deal).where(Deal.lead_id == lead.id)).one()
    assert r.url.path == f"/panel/deals/{deal.id}" and "Укажите сумму и ответственного" in r.text and "Открыть диалог с клиентом" in r.text
    assert f'href="/panel/deals/{deal.id}">Сделка</a>' in client.get("/panel/leads").text
    client.post(f"/panel/deals/from-lead/{lead.id}", data={"csrf": csrf_of(leads)})  # a second click opens the same deal
    refused = client.post(f"/panel/deals/from-lead/{test.id}", data={"csrf": csrf_of(leads)})
    assert "тестового чата" in refused.text
    with db.new_session() as s:
        assert len(s.exec(select(Deal).where(Deal.business_id == client.business.id)).all()) == 1


def test_stages_are_the_owner_s_and_staff_work_the_board(client):
    owner_page = client.get("/panel/deals/settings")
    assert owner_page.status_code == 200 and "Этапы сделок" in owner_page.text
    token = csrf_of(owner_page.text)
    r = client.post("/panel/deals/settings", data={"csrf": token, "name": "Показ"})
    assert "Этап «Показ» добавлен" in r.text
    deal = new_deal(client.business, title="Квартира")
    _board, st = board_of(client.business)
    page = client.get("/panel/deals/settings").text  # «Удалить» only where it would work
    assert f'/panel/deals/settings/{st["Новая"].id}/delete"' not in page and f'/panel/deals/settings/{st["Отказ"].id}/delete"' not in page
    assert f'/panel/deals/settings/{st["Переговоры"].id}/delete"' in page
    with db.new_session() as s:
        s.add(PanelUser(business_id=client.business.id, name="Айгерим", login="aigerim", password_hash=hash_password("staff-pass-1")))
        s.commit()
    client.post("/logout", data={"csrf": token})
    client.post("/login", data={"slug": "dom", "user": "aigerim", "password": "staff-pass-1", "csrf": csrf_of(client.get("/login").text)})
    board = client.get("/panel/deals")
    assert board.status_code == 200 and 'href="/panel/deals/settings"' not in board.text
    assert client.get("/panel/deals/settings").status_code == 403
    staff_token = csrf_of(board.text)
    assert client.post("/panel/deals/settings", data={"csrf": staff_token, "name": "Чужой"}).status_code == 403
    assert client.post(f"/panel/deals/{deal.id}/delete", data={"csrf": staff_token}).status_code == 403
    client.post(f"/panel/deals/{deal.id}/note", data={"csrf": staff_token, "text": "Позвонила клиенту"})
    with db.new_session() as s:
        note = s.exec(select(DealEvent).where(DealEvent.deal_id == deal.id, DealEvent.kind == "note")).one()
        assert note.who == "Айгерим" and s.get(Deal, deal.id) is not None


def test_another_business_s_deal_and_stage_are_not_found(client):
    other = agency("dom2")
    _board, theirs = board_of(other)
    stranger = new_deal(other, title="Чужая сделка")
    token = csrf_of(client.get("/panel/deals").text)
    mine = new_deal(client.business, title="Моя сделка")
    assert client.get(f"/panel/deals/{stranger.id}").status_code == 404
    assert client.post(f"/panel/deals/{mine.id}/move", data={"csrf": token, "stage_id": str(theirs["Успешно"].id)}).status_code == 404
    assert client.post(f"/panel/deals/settings/{theirs['Новая'].id}", data={"csrf": token, "name": "Взлом"}).status_code == 404
    assert "Чужая сделка" not in client.get("/panel/deals").text
    with db.new_session() as s:
        assert s.get(Deal, mine.id).stage_id != theirs["Успешно"].id and s.get(DealStage, theirs["Новая"].id).name == "Новая"


def test_the_owner_deletes_a_deal_with_its_history(client):
    token = csrf_of(client.get("/panel/deals").text)
    deal = new_deal(client.business, title="Ошибочная сделка")
    client.post(f"/panel/deals/{deal.id}/note", data={"csrf": token, "text": "Дубль"})
    r = client.post(f"/panel/deals/{deal.id}/delete", data={"csrf": token})
    assert r.status_code == 200 and "Сделка «Ошибочная сделка» удалена вместе с историей." in r.text
    with db.new_session() as s:
        assert s.get(Deal, deal.id) is None and not s.exec(select(DealEvent).where(DealEvent.deal_id == deal.id)).all()
