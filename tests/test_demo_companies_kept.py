"""Example companies on a server that keeps its database, and the founder's own numbers.

Found by the independent review of 15 Dec (#423). The examples got a 14-day trial and a week of free times once:
after 8 days nothing could be booked, after the trial the AI stopped answering in their chats, and «Пилот» counted
them as companies that left. The founder's weekly line counted them as companies on a trial and, a week later, as new
sign-ups."""

import dataclasses
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import api, billing, db, demo_companies, founder_digest, pilot, retention
from joop import signup as signup_module
from joop.models import Business, Conversation, Message, Payment, Slot
from joop.scheduler import Scheduler
from joop.timeutil import utc_to_local
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_saas import owner_login, saas_settings  # noqa: F401  (fixtures)

DAY = timedelta(days=1)


def demo_settings(saas_settings):  # noqa: F811
    return dataclasses.replace(saas_settings, demo_companies="restaurant, dental, hotel", demo_password="show-pass-12345")


def seed(settings) -> list[int]:
    with db.new_session() as s:
        return [b.id for b in demo_companies.seed(s, settings, NOW_UTC)]


def press_paid(s, business_id: int) -> None:
    """What «Оплатил» in the console does (joop/web/saas.py)."""
    pay = Payment(business_id=business_id, amount_som=3000, method="manual", period_days=30)
    s.add(pay)
    s.flush()
    billing.mark_paid(s, pay, NOW_UTC)


def free_times(business_id: int, now) -> int:
    with db.new_session() as s:
        b = s.get(Business, business_id)
        return len(api.bookable(s, b, None, utc_to_local(now, b.timezone).replace(tzinfo=None)))


def test_examples_do_not_run_out_on_a_server_that_keeps_its_database(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    cafe, dental, hotel = seed(settings)
    scheduler = Scheduler(rt, 300)
    rt.settings = settings
    for day in range(1, 41):  # forty days without a restart: the scheduler's rounds are all there is
        now = NOW_UTC + day * DAY
        scheduler.tick(now)
        with db.new_session() as s:
            for bid in (cafe, dental, hotel):
                state = billing.state(billing.get_subscription(s, bid), now)
                assert state.code == "trial" and state.days_left >= settings.trial_days - 1, (day, bid)
                assert billing.access_ok(s, bid, now), (day, bid)  # the AI answers in its chat
        assert free_times(dental, now) > 0 and free_times(cafe, now) > 0, day
    with db.new_session() as s:  # and no time was made twice
        starts = [(x.staff_id, x.start) for x in s.exec(select(Slot).where(Slot.business_id == dental)).all()]
        assert len(starts) == len(set(starts))


def test_a_start_on_a_kept_database_refreshes_the_examples(saas_settings, rt, engine, monkeypatch):  # noqa: F811
    from joop import timeutil

    settings = demo_settings(saas_settings)
    _, dental, _ = seed(settings)
    later = NOW_UTC + 20 * DAY
    assert free_times(dental, later) == 0
    monkeypatch.setattr(timeutil, "clock", lambda: later)  # the server was off for twenty days and starts now
    rt.settings = settings
    with TestClient(create_app(settings, rt)):
        assert free_times(dental, later) > 0
        with db.new_session() as s:
            assert billing.access_ok(s, dental, later)
            assert len(s.exec(select(Business)).all()) == 3  # nothing was made twice


def test_only_an_example_s_trial_is_renewed_and_only_while_it_is_a_trial(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    cafe, dental, _ = seed(settings)
    with db.new_session() as s:
        real = signup_module.register(s, slug="dent-plus", name="Дент Плюс", niche="dental", phone="0555 123 457",
                                      password="long-password", trial_days=14, now=NOW_UTC, contact_name="Айбек")
        press_paid(s, cafe)  # the founder showed «Оплатил» on one example
        sub = billing.get_subscription(s, dental)
        sub.status = "suspended"  # and «Пауза» on another
        s.add(sub)
        s.commit()
        real_id, real_ends = real.id, billing.get_subscription(s, real.id).trial_ends_at
        paid_until = billing.get_subscription(s, cafe).paid_until
    later = NOW_UTC + 10 * DAY
    with db.new_session() as s:
        demo_companies.keep_fresh(s, settings, later)
    with db.new_session() as s:
        assert billing.get_subscription(s, real_id).trial_ends_at == real_ends  # a real company's trial ends when it ends
        paid = billing.get_subscription(s, cafe)
        assert (paid.status, paid.paid_until) == ("active", paid_until)
        assert billing.get_subscription(s, dental).status == "suspended"


def test_the_founder_s_weekly_line_retention_and_pilot_do_not_count_examples(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    cafe, _, _ = seed(settings)
    with db.new_session() as s:
        signup_module.register(s, slug="dent-plus", name="Дент Плюс", niche="dental", phone="0555 123 457",
                               password="long-password", trial_days=14, now=NOW_UTC, contact_name="Айбек")
        press_paid(s, cafe)
        conv = Conversation(business_id=cafe, channel="web", chat_id="visitor-1", created_at=NOW_UTC, updated_at=NOW_UTC)
        s.add(conv)
        s.flush()
        s.add(Message(business_id=cafe, conversation_id=conv.id, role="customer", text="Сколько стоит плов?", created_at=NOW_UTC))
        s.commit()
    monday = NOW_UTC + 7 * DAY  # the week all of them appeared in has ended
    with db.new_session() as s:
        line = founder_digest.text(s, monday, settings.price_som)
        # one real company signed up and is on a trial; the example the founder marked paid is not revenue
        assert "Платящих 0 (0 сом/мес)" in line and "в пробном 1" in line and "Новых регистраций 1" in line, line
        rows, summary = retention.report(s, NOW_UTC + 31 * DAY)
        assert [r.business for r in rows] == ["Дент Плюс"] and summary.kept_30[1] == 1
        pilot_rows, _ = pilot.report(s, NOW_UTC - DAY, NOW_UTC + DAY, NOW_UTC + DAY)
        assert pilot_rows == []  # a visitor's chat with an example is not a pilot's dialogue


def test_the_console_says_the_examples_trial_renews_itself(saas_settings, rt, engine):  # noqa: F811
    settings = demo_settings(saas_settings)
    rt.settings = settings
    with TestClient(create_app(settings, rt)) as c:
        owner_login(c)
        assert "пробный период и свободное время у них продлеваются сами" in c.get("/owner").text
