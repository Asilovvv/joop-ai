"""The free plan for a solo master: the AI works for free, signs its replies with Joop (joop/free_plan.py)."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import billing, db, free_plan
from joop.agent.llm import AgentReply
from joop.models import Business, Payment, Staff, Subscription
from joop.web.app import create_app

from joop.agent.engine import handle_incoming
from joop.channels.base import IncomingMessage

from .conftest import NOW_UTC, FakeLLM
from .test_saas import app_client, owner_login, saas_settings  # noqa: F401  (fixtures)
from .test_web import login

BASE = "https://joop.test"


def say(business_id, rt, text, channel="whatsapp", chat="996555000111", llm=None):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage(channel, chat, "text", text, "Айбек", f"{channel}:{chat}:{text[:12]}"),
                              (lambda: llm) if llm else rt.get_llm, NOW_UTC, base_url=BASE)
        s.commit()
        return out


def _one_master(business_id: int) -> None:
    with db.new_session() as s:
        rows = s.exec(select(Staff).where(Staff.business_id == business_id).order_by(Staff.id)).all()
        for row in rows[1:]:
            row.active = False
            s.add(row)
        s.commit()


def test_free_plan_is_for_one_master_never_expires_and_ends_with_a_payment(settings, rt, business):
    with db.new_session() as s:
        billing.start_trial(s, s.get(Business, business.id), 14, NOW_UTC)
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        token = login(c)
        page = c.get("/panel/billing").text
        assert "Бесплатный тариф" in page and "Перейти на бесплатный" not in page  # three masters: not offered
        _one_master(business.id)
        assert "Перейти на бесплатный" in c.get("/panel/billing").text
        r = c.post("/panel/billing/free", data={"csrf": token})
        assert "Вы на бесплатном тарифе" in r.text and "Отменить подписку" not in r.text
        with db.new_session() as s:
            sub = s.exec(select(Subscription)).one()
            assert sub.plan == "free"
            st = billing.state(sub, NOW_UTC + timedelta(days=400))
            assert st.active and st.code == "free" and st.label == "Бесплатный тариф"
        # a second master needs the paid plan
        r = c.post("/panel/staff", data={"csrf": token, "name": "Второй мастер"})
        assert "На бесплатном тарифе в разделе «Врачи» одна строка" in r.text
        with db.new_session() as s:
            assert len(free_plan.active_staff(s, business.id)) == 1
        # paying moves the business to the paid plan: no signature any more
        with db.new_session() as s:
            payment = Payment(business_id=business.id, amount_som=3000, method="manual", period_days=30)
            s.add(payment)
            s.flush()
            billing.mark_paid(s, payment, NOW_UTC)
            s.commit()
            sub = s.exec(select(Subscription)).one()
            assert sub.plan == "pro" and billing.state(sub, NOW_UTC).code == "active"


def test_free_plan_signs_the_first_reply_and_bookings(settings, rt, business):
    _one_master(business.id)
    with db.new_session() as s:
        sub = billing.start_trial(s, s.get(Business, business.id), 14, NOW_UTC)
        free_plan.switch(sub)
        s.commit()
    rt._llm = FakeLLM([AgentReply("Здравствуйте! Консультация — 500 сом."), AgentReply("Да, завтра есть 10:00.")])
    first = say(business.id, rt, "Сколько стоит консультация?")
    assert first.reply.endswith("\n\nКонсультация — 500 сом.\n\n— отвечает Joop AI, ИИ-администратор для бизнеса · https://joop.test/ai/aktish")
    assert say(business.id, rt, "А завтра можно?").reply == "Да, завтра есть 10:00."  # only the first reply
    rt._llm = FakeLLM([AgentReply("Саламатсызбы! Консультация 500 сом.")])
    ky = say(business.id, rt, "Саламатсызбы, консультация канча турат?", chat="996555000222")
    assert ky.reply.endswith("\n\n— Joop AI жооп берет, бизнес үчүн ИИ-администратор · https://joop.test/ai/aktish")
    rt._llm = FakeLLM([AgentReply("Чем помочь?")])
    assert say(business.id, rt, "Привет", channel="web", chat="web-abc").reply == "Чем помочь?"  # the page carries Joop's name


def test_signature_follows_a_booking_on_the_free_plan(settings, rt, business):
    from .conftest import first_free_slot

    _one_master(business.id)
    with db.new_session() as s:
        free_plan.switch(billing.start_trial(s, s.get(Business, business.id), 14, NOW_UTC))
        s.commit()
    slot = first_free_slot(business.id)
    llm = FakeLLM([AgentReply("Чем помочь?"), AgentReply("Есть завтра в 09:00. Записать?"),
                   AgentReply("Записала вас на четверг 05.11 в 09:00.",
                              booking={"slot_id": slot.id, "name": "Айбек", "phone": "0555 123 456", "service": "лечение кариеса"})])
    assert say(business.id, rt, "Привет", "telegram", "1001", llm).reply.endswith(
        "Чем помочь?\n\n— отвечает Joop AI, ИИ-администратор для бизнеса · https://joop.test/ai/aktish")
    assert say(business.id, rt, "Болит зуб, можно завтра?", "telegram", "1001", llm).reply == "Есть завтра в 09:00. Записать?"
    out = say(business.id, rt, "Да, Айбек 0555 123 456", "telegram", "1001", llm)
    assert out.booking_id is not None and out.reply.endswith("· https://joop.test/ai/aktish") and "— отвечает Joop AI" in out.reply


def test_owner_console_counts_free_businesses(business, app_client):
    _one_master(business.id)
    with db.new_session() as s:
        free_plan.switch(billing.start_trial(s, s.get(Business, business.id), 14, NOW_UTC))
        s.commit()
    owner_login(app_client)
    page = app_client.get("/owner").text
    assert "<b>1</b><span>бесплатно</span>" in page and "Бесплатный тариф" in page


def test_signature_link_counts_the_visit_and_the_signup_that_follows(business, rt, settings):
    """The free plan pays with distribution: the link says which business's AI the reader saw, the console counts it."""
    import dataclasses

    from fastapi.testclient import TestClient

    from joop.models import SignatureClick
    from joop.web.app import create_app
    from joop.web.demo import funnel
    from .test_saas import signup
    from .test_web import login

    rt.settings = dataclasses.replace(settings, owner_password="owner-pass-123", signup_enabled=True)
    with TestClient(create_app(rt.settings, rt, init=False)) as c:
        assert c.get("/ai/aktish", follow_redirects=False).headers["location"] == "/"
        assert c.get("/ai/nobody", follow_redirects=False).headers["location"] == "/"  # unknown slug: the site, no count
        with db.new_session() as s:
            assert [x.business_id for x in s.exec(select(SignatureClick)).all()] == [business.id]
        assert signup(c, name="Салон Гүл", niche="beauty").status_code == 303
        with db.new_session() as s:
            assert sorted(x.source for x in s.exec(select(Subscription)).all()) == ["signup-ai"]
            f = funnel(s, NOW_UTC - timedelta(days=1))
            assert f.ai_clicks == 1 and f.ai_signups == 1 and f.signups == 1
    _one_master(business.id)
    with db.new_session() as s:
        free_plan.switch(billing.start_trial(s, s.get(Business, business.id), 14, NOW_UTC))
        s.commit()
    with TestClient(create_app(rt.settings, rt, init=False)) as c:
        login(c)
        assert "по вашей подписи на сайт Joop перешли 1 чел." in c.get("/panel/billing").text


def test_the_sign_up_example_masters_do_not_count_as_masters(engine):
    """A new salon gets two example masters; the billing page told a solo owner «у вас больше одного мастера»."""
    from joop import free_plan
    from joop.presets import create_business

    with db.new_session() as s:
        b = create_business(s, slug="lotos", name="Салон Лотос", password="long-password", niche="beauty", demo=True, now_utc=NOW_UTC)
        s.commit()
        example = s.exec(select(Staff).where(Staff.business_id == b.id, Staff.active == True)).all()  # noqa: E712
        assert len(example) >= 2 and free_plan.active_staff(s, b.id) == [] and free_plan.eligible(s, b.id)
        s.add(Staff(business_id=b.id, name="Алина", role="мастер маникюра"))
        s.commit()
        assert [x.name for x in free_plan.active_staff(s, b.id)] == ["Алина"] and free_plan.eligible(s, b.id)
        s.add(Staff(business_id=b.id, name="Жибек", role="парикмахер"))
        s.commit()
        assert not free_plan.eligible(s, b.id)  # two real masters: the paid plan
        b.example_ok = True  # the owner said the example people are real: then they count
        s.add(b)
        s.commit()
        assert len(free_plan.active_staff(s, b.id)) == len(example) + 2


def test_niche_lists_go_by_russian_name_with_other_business_last():
    from joop.niches import all_packs, picker_packs

    labels = [p.label for p in picker_packs().values()]
    listed = {k for k, p in all_packs().items() if not p.hidden}  # the variants of «Другой бизнес» are not listed
    assert set(picker_packs()) == listed and labels[-1] == "Другой бизнес"
    assert labels[:-1] == sorted(labels[:-1], key=str.casefold)


def test_on_the_free_plan_the_example_cannot_quietly_become_a_second_master(settings, rt, engine):
    """Otherwise renaming the second example master, or «это наши настоящие данные», stops the AI (access_ok)."""
    from joop.presets import create_business

    from .test_web import csrf_of

    with db.new_session() as s:
        b = create_business(s, slug="lotos", name="Салон Лотос", password="long-password", niche="beauty", demo=True, now_utc=NOW_UTC)
        billing.start_trial(s, b, 14, NOW_UTC)
        s.commit()
        bid = b.id
        first, second = s.exec(select(Staff).where(Staff.business_id == bid).order_by(Staff.id)).all()[:2]
    with TestClient(create_app(settings, rt, init=False)) as c:
        page = c.get("/login").text
        c.post("/login", data={"slug": "lotos", "password": "long-password", "csrf": csrf_of(page)})
        token = csrf_of(c.get("/panel/billing").text)
        assert "Вы на бесплатном тарифе" in c.post("/panel/billing/free", data={"csrf": token}).text  # a solo owner, example aside
        c.post(f"/panel/staff/{first.id}", data={"csrf": token, "name": "Алина", "role": "мастер"})  # her own: fine
        r = c.post(f"/panel/staff/{second.id}", data={"csrf": token, "name": "Жибек", "role": "мастер"})
        assert "На бесплатном тарифе в разделе «Мастера» одна строка" in r.text
        r = c.post("/panel/example/ok", data={"csrf": token})
        assert "в примере их несколько" in r.text
    with db.new_session() as s:
        assert s.get(Staff, first.id).name == "Алина" and s.get(Staff, second.id).name == second.name
        assert not s.get(Business, bid).example_ok
        assert billing.access_ok(s, bid, NOW_UTC)  # the AI still answers
