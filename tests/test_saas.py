import dataclasses
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import billing, db
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.models import Business, Conversation, Message, Payment, Prospect, Service, Subscription
from joop.web.app import create_app
from joop.timeutil import utc_to_local, utcnow
from joop.web.saas import slugify

from .conftest import NOW_UTC


def csrf_of(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match, "no csrf token on page"
    return match.group(1)


@pytest.fixture
def saas_settings(settings):
    return dataclasses.replace(settings, owner_password="owner-pass-123", price_som=3000, trial_days=14,
                               freedompay_merchant_id="555", freedompay_secret_key="fp-secret")


@pytest.fixture
def app_client(saas_settings, rt, engine):
    rt.settings = saas_settings
    with TestClient(create_app(saas_settings, rt, init=False)) as c:
        yield c


def signup(client, name="Ак-Тиш Дент", niche="dental", password="long-password", phone="0555 123 456"):
    token = csrf_of(client.get("/signup").text)
    return client.post("/signup", data={"name": name, "niche": niche, "contact_name": "Бектур", "phone": phone,
                                        "password": password, "csrf": token}, follow_redirects=False)


def owner_login(client):
    token = csrf_of(client.get("/owner/login").text)
    r = client.post("/owner/login", data={"password": "owner-pass-123", "csrf": token}, follow_redirects=False)
    assert r.headers["location"] == "/owner"
    return csrf_of(client.get("/owner").text)


def test_slugify_transliterates_kyrgyz_and_russian():
    assert slugify("Ак-Тиш Дент") == "ak-tish-dent"
    assert slugify("Өрүк Кафе №1") == "oruk-kafe-1"
    assert slugify("!!!") == "biz"


def test_signup_creates_business_with_demo_data_and_trial(app_client):
    r = signup(app_client)
    assert r.status_code == 303 and r.headers["location"] == "/panel/setup"
    page = app_client.get("/panel/setup").text
    assert "Запуск" in page and "Пробный период" in page and "ak-tish-dent" in page
    assert "Следующий шаг" in page and "Открыть тестовый чат" in page
    with db.new_session() as s:
        b = s.exec(select(Business).where(Business.slug == "ak-tish-dent")).one()
        sub = billing.get_subscription(s, b.id)
        assert b.niche == "dental" and sub.status == "trial" and sub.contact_phone == "0555 123 456"
        assert b.phone == "0555 123 456" and b.address == ""  # the demo's fake contacts are not kept
        assert s.exec(select(Service).where(Service.business_id == b.id)).first() is not None  # demo price list


def test_signup_rejects_short_password_and_bots(app_client):
    r = signup(app_client, password="short")
    assert r.headers["location"] == "/signup"
    token = csrf_of(app_client.get("/signup").text)
    app_client.post("/signup", data={"name": "Bot", "phone": "0555123456", "password": "long-password",
                                     "website": "spam", "csrf": token})
    with db.new_session() as s:
        assert s.exec(select(Business)).all() == []


def test_second_business_with_same_name_gets_unique_login(app_client, saas_settings, rt):
    signup(app_client)
    with TestClient(create_app(saas_settings, rt, init=False)) as other:
        signup(other)
    with db.new_session() as s:
        slugs = sorted(b.slug for b in s.exec(select(Business)).all())
    assert slugs == ["ak-tish-dent", "ak-tish-dent-2"]


def test_owner_who_forgot_the_login_signs_in_with_the_phone(app_client, saas_settings, rt):
    r = signup(app_client, phone="0555 123 456")
    assert "или телефон 0555 123 456" in app_client.get(r.headers["location"]).text
    app_client.post("/logout", data={"csrf": csrf_of(app_client.get("/panel").text)})

    def login(who):
        with TestClient(create_app(saas_settings, rt, init=False)) as c:
            token = csrf_of(c.get("/login").text)
            return c.post("/login", data={"slug": who, "password": "long-password", "csrf": token}, follow_redirects=False)

    assert login("+996 555 123456").headers["location"].startswith("/panel")  # any way of writing the same number
    assert login("0555 999 999").headers["location"] == "/login"
    with TestClient(create_app(saas_settings, rt, init=False)) as other:  # a second company with the same phone
        signup(other, name="Ак-Тиш Дент 2", phone="0555123456")
    assert login("0555 123 456").headers["location"] == "/login"  # ambiguous: the login is needed
    assert login("ak-tish-dent").headers["location"].startswith("/panel")


def test_subscription_states_and_ai_gate(engine, business, llm):
    now = NOW_UTC
    with db.new_session() as s:
        b = s.get(Business, business.id)
        assert billing.access_ok(s, b.id, now)  # no subscription row: never blocked
        sub = billing.start_trial(s, b, 14, now)
        assert billing.state(sub, now).code == "trial"
        assert billing.state(sub, now + timedelta(days=15)).code == "grace"
        assert billing.state(sub, now + timedelta(days=18)).code == "expired"
        sub.trial_ends_at = now - timedelta(days=10)
        s.add(sub)
        s.commit()
        incoming = IncomingMessage("telegram", "42", "text", "Сколько стоит чистка?", "Айбек", "m1")
        outcome = handle_incoming(s, b, incoming, lambda: llm, now)
        assert outcome.skipped == "subscription" and llm.calls == []


def test_payment_extends_period_once(engine, business):
    now = NOW_UTC
    with db.new_session() as s:
        billing.start_trial(s, s.get(Business, business.id), 14, now)
        pay = Payment(business_id=business.id, amount_som=3000)
        s.add(pay)
        s.flush()
        sub = billing.mark_paid(s, pay, now)  # paid on the trial's first day: the trial's days are not lost
        assert sub.status == "active" and sub.paid_until == now + timedelta(days=14 + 30)
        billing.mark_paid(s, pay, now)  # a repeated callback does not add a second month
        assert sub.paid_until == now + timedelta(days=14 + 30)
        assert billing.mrr(s, now, 3000) == 3000


def test_freedompay_signature_roundtrip():
    params = {"pg_order_id": "7", "pg_amount": "3000", "pg_salt": "abc"}
    params["pg_sig"] = billing.fp_sign("result", params, "fp-secret")
    assert billing.fp_verify("result", params, "fp-secret")
    assert not billing.fp_verify("result", {**params, "pg_amount": "1"}, "fp-secret")
    assert "<pg_status>ok</pg_status>" in billing.fp_reply("result", "ok", "Принято", "fp-secret")


def _callback(client, payment_id, amount, result="1", secret="fp-secret"):
    params = {"pg_order_id": str(payment_id), "pg_amount": str(amount), "pg_result": result,
              "pg_payment_id": "fp-1", "pg_salt": "xyz"}
    params["pg_sig"] = billing.fp_sign("result", params, secret)
    return client.post("/billing/freedompay/result", data=params)


def test_card_payment_flow_and_callback(app_client, rt):
    signup(app_client)

    class FakeResponse:
        text = "<response><pg_status>ok</pg_status><pg_payment_id>fp-1</pg_payment_id><pg_redirect_url>https://pay.test/x</pg_redirect_url></response>"

    sent = {}

    class FakeHttp:
        def post(self, url, data):
            sent["url"], sent["data"] = url, data
            return FakeResponse()

    rt.http = FakeHttp()
    token = csrf_of(app_client.get("/panel/billing").text)
    r = app_client.post("/panel/billing/pay", data={"method": "card", "csrf": token}, follow_redirects=False)
    assert r.headers["location"] == "https://pay.test/x"
    assert sent["url"].endswith("/init_payment.php") and sent["data"]["pg_amount"] == "3000"
    assert billing.fp_verify("init_payment.php", sent["data"], "fp-secret")
    pid = int(sent["data"]["pg_order_id"])

    assert _callback(app_client, pid, 3000, secret="wrong").status_code == 403
    bad = _callback(app_client, pid, 10)
    assert "<pg_status>error</pg_status>" in bad.text
    ok = _callback(app_client, pid, 3000)
    assert ok.status_code == 200 and "<pg_status>ok</pg_status>" in ok.text
    with db.new_session() as s:
        assert s.get(Payment, pid).status == "paid"
        assert s.exec(select(Subscription)).one().status == "active"


def test_manual_payment_waits_for_owner(app_client):
    signup(app_client)
    token = csrf_of(app_client.get("/panel/billing").text)
    app_client.post("/panel/billing/pay", data={"method": "manual", "csrf": token})
    with db.new_session() as s:
        pay = s.exec(select(Payment)).one()
        assert pay.status == "pending" and pay.method == "manual"
    token = owner_login(app_client)
    assert "Ждут подтверждения" in app_client.get("/owner").text
    app_client.post(f"/owner/payment/{pay.id}", data={"action": "confirm", "csrf": token})
    with db.new_session() as s:
        assert s.get(Payment, pay.id).status == "paid"


def test_test_chat_answers_from_the_panel(app_client, llm):
    signup(app_client)
    llm.replies.append(AgentReply("Чистка стоит 2500 сом."))
    token = csrf_of(app_client.get("/panel/try").text)
    app_client.post("/panel/try", data={"text": "Сколько стоит чистка?", "csrf": token})
    page = app_client.get("/panel/try").text
    assert "Сколько стоит чистка?" in page and "Чистка стоит 2500 сом." in page
    assert "✓" in app_client.get("/panel/setup").text  # "test the AI" step is done


def test_telegram_one_step_connect(app_client, rt):
    signup(app_client)
    rt.tg.get_me = lambda: {"username": "aktish_bot"}
    rt.tg.set_webhook = lambda url, secret: url.endswith("/webhooks/telegram/ak-tish-dent")
    token = csrf_of(app_client.get("/panel/setup").text)
    r = app_client.post("/panel/setup/telegram", data={"token": "not-a-token", "csrf": token})
    assert "не похоже на токен" in r.text
    r = app_client.post("/panel/setup/telegram", data={"token": "123456789:" + "A" * 35, "csrf": token})
    assert "@aktish_bot подключён" in r.text


def test_a_token_telegram_rejects_is_not_saved(app_client, rt):
    signup(app_client)
    rt.tg.get_me = lambda: None  # Telegram says the token is wrong
    token = csrf_of(app_client.get("/panel/setup").text)
    r = app_client.post("/panel/setup/telegram", data={"token": "123456789:" + "B" * 35, "csrf": token})
    assert "бот не подключён" in r.text
    with db.new_session() as s:
        assert s.exec(select(Business)).one().telegram_bot_token == ""  # the panel must not show it as connected
    assert "Telegram: подключён" not in app_client.get("/panel").text


def test_owner_console_requires_password_and_manages_businesses(app_client, saas_settings, rt, engine):
    assert app_client.get("/owner", follow_redirects=False).headers["location"] == "/owner/login"
    signup(app_client)
    token = owner_login(app_client)
    page = app_client.get("/owner").text
    assert "Ак-Тиш Дент" in page and "Пробный период" in page
    with db.new_session() as s:
        bid = s.exec(select(Business)).one().id
    app_client.post(f"/owner/business/{bid}", data={"action": "paid", "csrf": token})
    assert "3 000" in app_client.get("/owner").text  # MRR
    r = app_client.post(f"/owner/business/{bid}", data={"action": "login", "csrf": token}, follow_redirects=False)
    assert r.headers["location"] == "/panel/setup"

    closed = dataclasses.replace(saas_settings, owner_password="")
    with TestClient(create_app(closed, rt, init=False)) as c:
        assert c.get("/owner/login").status_code == 404


def test_owner_login_wrong_password(app_client):
    token = csrf_of(app_client.get("/owner/login").text)
    app_client.post("/owner/login", data={"password": "nope", "csrf": token})
    assert app_client.get("/owner", follow_redirects=False).headers["location"] == "/owner/login"


def test_prospects_import_draft_and_demo(app_client, llm):
    token = owner_login(app_client)
    csv_text = "name,niche,phone,instagram,notes,language\nДент Плюс,dental,0555 111 222,dentplus,2 филиала,ru\nӨрүк,restaurant,,oruk.kg,,ky"
    app_client.post("/owner/prospects", data={"csv_text": csv_text, "csrf": token})
    with db.new_session() as s:
        items = s.exec(select(Prospect).order_by(Prospect.id)).all()
    assert [p.name for p in items] == ["Дент Плюс", "Өрүк"] and items[1].language == "ky"

    llm.write = lambda instruction, facts, usage: "Здравствуйте! " + facts.splitlines()[0]
    app_client.post(f"/owner/prospects/{items[0].id}", data={"action": "draft", "csrf": token})
    r = app_client.post(f"/owner/prospects/{items[0].id}", data={"action": "demo", "csrf": token})
    assert "Здравствуйте! Business: Дент Плюс" in r.text and "Демо создано" in r.text
    with db.new_session() as s:
        p = s.get(Prospect, items[0].id)
        assert p.status == "demo" and p.demo_business_id is not None
        assert billing.get_subscription(s, p.demo_business_id).source == "prospect"


def test_test_chat_has_a_daily_limit(app_client, monkeypatch):
    import joop.web.saas as saas

    monkeypatch.setattr(saas, "TRY_DAILY_LIMIT", 1)
    signup(app_client)
    token = csrf_of(app_client.get("/panel/try").text)
    app_client.post("/panel/try", data={"text": "Привет", "csrf": token})
    r = app_client.post("/panel/try", data={"text": "Ещё раз", "csrf": token})
    assert "не больше 1 сообщений" in r.text


def test_partner_referral_commission_and_payout(app_client, saas_settings, rt):
    from joop.models import Partner, PartnerPayout, Referral

    token = owner_login(app_client)
    r = app_client.post("/owner/partners", data={"name": "Айбек SMM", "percent": "20", "csrf": token})
    assert "Партнёр добавлен" in r.text
    with db.new_session() as s:
        partner = s.exec(select(Partner)).one()
    assert partner.code == "aybek-smm"

    with TestClient(create_app(saas_settings, rt, init=False)) as visitor:
        assert visitor.get(f"/r/{partner.code}", follow_redirects=False).headers["location"] == "/"
        signup(visitor, name="Дент Плюс")
    with TestClient(create_app(saas_settings, rt, init=False)) as stranger:
        stranger.get("/r/unknown-code")
        signup(stranger, name="Без партнёра")
    with db.new_session() as s:
        refs = s.exec(select(Referral)).all()
        assert len(refs) == 1 and s.get(Business, refs[0].business_id).name == "Дент Плюс"
        bid = refs[0].business_id

    app_client.post(f"/owner/business/{bid}", data={"action": "paid", "csrf": token})  # 3000 som
    page = app_client.get(f"/partner/{partner.secret}").text
    assert "Дент Плюс" in page and "600" in page  # 20% of 3000
    app_client.post(f"/owner/partners/{partner.id}", data={"action": "payout", "amount": "600", "csrf": token})
    with db.new_session() as s:
        from joop import partners

        st = partners.stats(s, s.get(Partner, partner.id), NOW_UTC + timedelta(days=365))
        assert st.earned_som == 600 and st.owed_som == 0 and len(s.exec(select(PartnerPayout)).all()) == 1
    assert app_client.get("/partner/short").status_code == 404


def test_weekly_report_counts_what_the_ai_did(engine, business):
    from joop.models import Booking, Conversation, Message
    from joop.scheduler import weekly_report_text

    with db.new_session() as s:
        b = s.get(Business, business.id)
        assert weekly_report_text(s, b, NOW_UTC) is None  # quiet week: nothing to send
        conv = Conversation(business_id=b.id, channel="telegram", chat_id="1")
        s.add(conv)
        s.flush()
        s.add(Message(business_id=b.id, conversation_id=conv.id, role="customer", text="Можно завтра?",
                      created_at=NOW_UTC - timedelta(days=1), off_hours=True))
        s.add(Booking(business_id=b.id, conversation_id=conv.id, start=NOW_UTC, source="ai",
                      created_at=NOW_UTC - timedelta(days=1), created_off_hours=True))
        s.commit()
        text = weekly_report_text(s, b, NOW_UTC)
    assert "Ответил 1 клиентам, из них 1 — в нерабочее время" in text and "записей 1" in text


def test_landing_shows_price_niches_and_signup_preselects_niche(app_client):
    page = app_client.get("/").text
    assert "3 000 сом" in page and "/signup?niche=restaurant" in page and 'href="/signup"' in page
    # the ROI calculator: inputs with honest defaults, the price as data, the salary source named
    assert 'id="roi"' in page and 'data-price="3000"' in page and 'name="salary" type="number" min="0" max="1000000" value="40000"' in page
    assert "hh.ru" in page and 'data-roi-out' in page
    form = app_client.get("/signup?niche=restaurant").text
    assert 'value="restaurant" selected' in form


def test_days_left_rounds_up():
    from datetime import timedelta

    from joop.billing import _days

    assert _days(timedelta(days=13, hours=23)) == 14 and _days(timedelta(hours=1)) == 1
    assert _days(timedelta(0)) == 0 and _days(timedelta(hours=-5)) == 0


def test_test_chat_booking_is_marked_and_a_new_dialogue_cancels_it(app_client, llm):
    from joop.models import Booking, Slot

    signup(app_client)
    with db.new_session() as s:
        b = s.exec(select(Business)).one()
        now_local = utc_to_local(utcnow(), b.timezone)
        slot = s.exec(select(Slot).where(Slot.business_id == b.id, Slot.status == "free", Slot.start > now_local + timedelta(hours=3))
                      .order_by(Slot.start)).first()
    llm.replies.append(AgentReply("Записала вас!", booking={"slot_id": slot.id, "name": "Тест", "phone": "0555 123 456"}))
    token = csrf_of(app_client.get("/panel/try").text)
    r = app_client.post("/panel/try", data={"text": "Запишите меня, Тест, 0555 123 456", "csrf": token})
    assert "Это тестовая запись" in r.text and "«Новый диалог» её отменит" in r.text
    with db.new_session() as s:
        assert s.get(Slot, slot.id).status == "booked"
    r = app_client.post("/panel/try/reset", data={"csrf": token})
    assert "Тестовые записи отменены, время снова свободно: 1." in r.text
    with db.new_session() as s:
        assert s.exec(select(Booking)).one().status == "cancelled" and s.get(Slot, slot.id).status == "free"


def test_channels_page_connects_telegram_only_after_telegram_accepts_the_token(app_client, rt):
    signup(app_client)
    page = app_client.get("/panel/channels").text
    assert 'action="/panel/setup/telegram"' in page and 'name="back" value="/panel/channels"' in page
    assert page.index('id="webchat"') < page.index('id="telegram"')  # what works at once comes first
    assert "META_VERIFY_TOKEN" not in page and "Адреса для подключения" not in page  # server settings are not the owner's job
    token, good = csrf_of(page), "123456789:" + "C" * 35

    rt.tg.get_me = lambda: None
    r = app_client.post("/panel/setup/telegram", data={"token": good, "back": "/panel/channels", "csrf": token})
    assert r.url.path == "/panel/channels" and "бот не подключён" in r.text
    with db.new_session() as s:
        assert s.exec(select(Business)).one().telegram_bot_token == ""

    # the old «Сохранить каналы» form no longer saves a bot token unchecked
    app_client.post("/panel/channels", data={"csrf": token, "telegram_bot_token": good})
    with db.new_session() as s:
        assert s.exec(select(Business)).one().telegram_bot_token == ""

    rt.tg.get_me = lambda: {"username": "salon_bot"}
    rt.tg.set_webhook = lambda url, secret: url.endswith("/webhooks/telegram/ak-tish-dent")
    r = app_client.post("/panel/setup/telegram", data={"token": good, "back": "/panel/channels", "csrf": token})
    assert r.url.path == "/panel/channels" and "Бот @salon_bot подключён" in r.text and "Отключить бота" in r.text
    r = app_client.post("/panel/setup/telegram", data={"token": good, "back": "https://evil.example/", "csrf": token})
    assert r.url.path == "/panel/setup"  # only our own pages

    deleted = []
    rt.tg.delete_webhook = lambda: deleted.append(True) or True
    r = app_client.post("/panel/channels/telegram/disconnect", data={"csrf": token})
    assert "Бот отключён" in r.text and deleted == [True]
    with db.new_session() as s:
        assert s.exec(select(Business)).one().telegram_bot_token == ""


def test_whatsapp_and_instagram_fields_only_when_the_server_is_set_up_for_meta(saas_settings, rt, engine):
    closed = dataclasses.replace(saas_settings, meta_verify_token="", meta_app_secret="", instagram_app_secret="")
    rt.settings = closed
    with TestClient(create_app(closed, rt, init=False)) as c:
        signup(c)
        page = c.get("/panel/channels").text
    assert 'name="wa_phone_number_id"' not in page and "подключает команда Joop" in page
    rt.settings = saas_settings
    with TestClient(create_app(saas_settings, rt, init=False)) as c:
        signup(c, name="Салон Два", phone="0555 765 432")
        assert 'name="wa_phone_number_id"' in c.get("/panel/channels").text


def test_playbook_page_for_the_founder(app_client):
    assert app_client.get("/owner/playbook", follow_redirects=False).headers["location"] == "/owner/login"
    owner_login(app_client)
    page = app_client.get("/owner/playbook").text
    assert "Как продавать: первые 10" in page and "Видео-разбор" in page and "Возражения" in page and "3 000 сом" in page


def test_setup_shows_one_next_step_test_chat_first_and_what_contacts_lack(business):
    from joop.web.saas import checklist, next_step

    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.address = ""
        items = checklist(s, b, NOW_UTC)
        assert "Осталось указать: адрес." in items[0]["hint"]
        step = next_step(items)
        assert step["key"] == "try" and step["action"] == "Открыть тестовый чат"  # the quick win first
        s.add(Conversation(business_id=b.id, channel="console", chat_id="t"))
        s.flush()
        assert next_step(checklist(s, b, NOW_UTC))["key"] == "contacts"  # then the list order
        assert next_step([{**i, "done": True} for i in items]) is None


def test_one_tap_admin_link_and_bot_link_on_the_checklist(business):
    from joop.agent.engine import handle_incoming
    from joop.channels.base import IncomingMessage
    from joop.dispatch import admin_link
    from joop.web.saas import checklist

    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.telegram_bot_token, b.telegram_bot_username, b.admin_link_code, b.admin_chat_ids = "1:x", "aktish_bot", "12345678", ""
        items = {i["key"]: i for i in checklist(s, b, NOW_UTC)}
        assert items["admin"]["href"] == "https://t.me/aktish_bot?start=admin_12345678" and items["admin"]["external"]
        assert "t.me/aktish_bot" in items["real"]["hint"] and items["real"]["href"] == "/panel/card"
        wrong = handle_incoming(s, b, IncomingMessage("telegram", "500", "command", "/start admin_00000000", "Чужой", "t1"), lambda: None, NOW_UTC)
        assert "не подошёл" in wrong.reply and b.admin_chat_ids == ""
        out = handle_incoming(s, b, IncomingMessage("telegram", "501", "command", "/start admin_12345678", "Бектур", "t2"), lambda: None, NOW_UTC)
        assert out.reply.startswith("Готово") and b.admin_chat_ids == "501"
        b.telegram_bot_token = ""
        assert admin_link(b) == ""


def test_admin_code_is_never_stored_rotates_after_use_and_wrong_codes_are_capped(business):
    """Review of #122-#131, findings 1 and 5."""
    from joop.agent import engine
    from joop.agent.engine import handle_incoming
    from joop.channels.base import IncomingMessage

    engine._admin_misses.clear()
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.admin_link_code, b.admin_chat_ids = "12345678", ""
        out = handle_incoming(s, b, IncomingMessage("telegram", "601", "command", "/start admin_12345678", "Бектур", "u1"), lambda: None, NOW_UTC)
        assert out.reply.startswith("Готово") and b.admin_chat_ids == "601"
        assert b.admin_link_code != "12345678" and len(b.admin_link_code) == 8  # a used code is replaced
        assert s.exec(select(Conversation).where(Conversation.chat_id == "601")).first() is None  # not a customer, code not kept
        assert "12345678" not in str([m.text for m in s.exec(select(Message)).all()])
        for i in range(engine.ADMIN_TRIES_PER_DAY):
            handle_incoming(s, b, IncomingMessage("telegram", "700", "command", f"/admin 0000000{i}", "x", f"w{i}"), lambda: None, NOW_UTC)
        out = handle_incoming(s, b, IncomingMessage("telegram", "700", "command", f"/admin {b.admin_link_code}", "x", "w-last"), lambda: None, NOW_UTC)
        assert "Слишком много попыток" in out.reply and "700" not in b.admin_chat_ids  # even the right code waits for tomorrow
    engine._admin_misses.clear()


def test_owner_memo_is_printable_filled_and_founder_only(app_client):  # noqa: F811
    assert signup(app_client).status_code == 303
    with db.new_session() as s:
        b = s.exec(select(Business).where(Business.slug == "ak-tish-dent")).one()
        b.telegram_bot_token, b.telegram_bot_username = "1:x", "aktish_bot"
        s.add(b)
        s.commit()
        bid = b.id
    app_client.cookies.clear()
    assert app_client.get(f"/owner/business/{bid}/memo", follow_redirects=False).status_code in (303, 401, 403)
    owner_login(app_client)
    page = app_client.get(f"/owner/business/{bid}/memo").text
    assert "Памятка: Ак-Тиш Дент" in page and "ak-tish-dent" in page and "t.me/aktish_bot" in page and "уже подключён" in page
    assert "@page" in page and "Первые 15 минут" in page
    assert "/admin" not in page and "admin_" not in page  # the alerts code is not printed on paper
    assert f"/owner/business/{bid}/memo" in app_client.get("/owner").text
    assert app_client.get("/owner/business/999999/memo").status_code == 404


def test_signup_limit_by_address_survives_a_cleared_cookie(saas_settings, rt, engine):
    """Security review F5: the only limit on /signup was half a minute kept in the visitor's cookie, so a script
    that dropped the cookie could make companies without end. The app's limit by address now covers the site too."""
    rt.settings = saas_settings
    made = []
    for n in range(5):  # a new client each time: no cookie is carried over
        with TestClient(create_app(saas_settings, rt, init=False)) as c:
            made.append(signup(c, name=f"Компания {n}", phone=f"0555 100 20{n}").headers["location"])
            told = c.get("/signup").text
    assert made == ["/panel/setup"] * 3 + ["/signup"] * 2
    with db.new_session() as s:
        assert len(s.exec(select(Business)).all()) == 3
    with TestClient(create_app(saas_settings, rt, init=False)) as c:
        r = c.post("/api/mobile/signup", json={"name": "Из приложения", "niche": "dental", "phone": "0555 100 209",
                                               "password": "long-password"})
        assert r.status_code == 429  # one count for the site and the app
    assert "несколько компаний" in told  # the person is told why


def test_a_refused_signup_form_does_not_use_up_the_address(app_client):
    for _ in range(4):
        assert signup(app_client, password="short").headers["location"] == "/signup"
    app_client.cookies.clear()
    assert signup(app_client).headers["location"] == "/panel/setup"


def test_signup_limit_counts_an_ipv6_network_and_forgets_what_it_gave_back(monkeypatch):
    """Independent review, 7 Dec: every address ever seen stayed in memory, even one whose form was refused, and
    a script on IPv6 had a fresh address for each sign-up."""
    from joop import signup as limit

    limit._signups.clear()
    for n in range(1000):  # refused forms from a thousand addresses
        assert limit.reserve(f"10.0.{n // 250}.{n % 250}", 100.0 + n)
        limit.give_back(f"10.0.{n // 250}.{n % 250}", 100.0 + n)
    assert limit._signups == {}
    took = [limit.reserve(f"2a03:2880:f10d:83::{n:x}", 500.0) for n in range(5)]  # one home network, five addresses
    assert took == [True] * 3 + [False] * 2
    assert limit.reserve("2a03:2880:f10d:84::1", 500.0)  # the neighbour's network is not counted with it

    monkeypatch.setattr(limit, "SIGNUP_ADDRESSES", 4)
    limit._signups.clear()
    assert all(limit.reserve(f"10.1.0.{n}", 1000.0) for n in range(4))
    assert not limit.reserve("10.1.0.9", 1500.0)  # the memory is full of this hour's sign-ups
    assert limit.reserve("10.1.0.9", 1000.0 + 3601) and len(limit._signups) == 1  # an hour on, the old ones are forgotten


def test_a_signup_that_could_not_be_saved_gives_its_place_back(app_client, monkeypatch):
    from sqlmodel import Session

    from joop import signup as limit

    def fail(self):
        raise RuntimeError("database is locked")

    with monkeypatch.context() as m:
        m.setattr(Session, "commit", fail)
        try:
            signup(app_client)
        except RuntimeError:
            pass
    assert limit._signups == {}
