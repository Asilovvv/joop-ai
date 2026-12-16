"""A demo server's example companies are never the founder's revenue, and refreshing them costs nothing between days.

Found by the independent review of 16 Dec: after «Оплатил» was pressed on an example to show the button, the console's
header said «3 000 сом в месяц (оплаченные)», «3 000 сом получено за 30 дней», «1 платят», while the weekly line for
the same state said «Платящих 0». And keep_fresh opened free times again on every round of the scheduler when the day
a week ahead was a day off, and read every example's YAML on every round."""

import dataclasses
import re
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import annual, db, demo_companies, profile
from joop import signup as signup_module
from joop.models import Business
from joop.web.app import create_app

from .conftest import NOW_UTC
from .test_saas import owner_login, saas_settings  # noqa: F401  (fixtures)


def stat(home: str, label: str) -> str:
    return re.search(rf"<b>([^<]*)</b><span>{re.escape(label)}</span>", home).group(1)


def test_an_example_marked_paid_is_not_revenue_and_a_real_company_is(saas_settings, rt, engine):  # noqa: F811
    settings = dataclasses.replace(saas_settings, demo_companies="restaurant, dental", demo_password="show-pass-12345")
    rt.settings = settings
    with TestClient(create_app(settings, rt)) as c:
        with db.new_session() as s:
            cafe = s.exec(select(Business).where(Business.slug == "demo-restaurant")).one().id
        csrf = owner_login(c)
        c.post(f"/owner/business/{cafe}", data={"action": "paid", "csrf": csrf})  # showing the button on an example
        home = c.get("/owner").text
        assert stat(home, "сом в месяц (оплаченные)") == "0" and stat(home, "сом получено за 30 дней") == "0"
        assert stat(home, "платят") == "0" and stat(home, "на пробном") == "0"  # the examples are not counted up there
        assert "Компании по сферам (2)" in home  # they are listed, marked «пример»
        row = re.search(r'<td><a href="/owner\?niche=restaurant#companies">[^<]*</a></td>(.*?)</tr>', home, re.S).group(1)
        assert [re.sub(r"\s+", " ", x).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)][:3] == ["1", "0", "0"]
        # a real company that pays is revenue
        with db.new_session() as s:
            real = signup_module.register(s, slug="dent-plus", name="Дент Плюс", niche="dental", phone="0555 123 457",
                                          password="long-password", trial_days=14, now=NOW_UTC, contact_name="Айбек")
            s.commit()
            real_id = real.id
        c.post(f"/owner/business/{real_id}", data={"action": "paid", "csrf": csrf})
        home = c.get("/owner").text
        assert stat(home, "сом в месяц (оплаченные)") == "3 000" and stat(home, "платят") == "1"
    with db.new_session() as s:  # the year offer is for real customers only
        assert all(c.business.id != cafe for c in annual.candidates(s, NOW_UTC + timedelta(days=25), 3000, 10))


def test_refreshing_examples_does_nothing_more_once_a_day_is_done(saas_settings, rt, engine, monkeypatch):  # noqa: F811
    settings = dataclasses.replace(saas_settings, demo_companies="dental", demo_password="show-pass-12345")
    with db.new_session() as s:
        [dental] = demo_companies.seed(s, settings, NOW_UTC)
        dental.days_off = ",".join(str(d) for d in range(1, 8) if d != NOW_UTC.isoweekday())  # open one day a week
        s.add(dental)
        s.commit()
    calls, reads = [], []
    real_open, real_load = demo_companies.open_times, profile.load_profile
    monkeypatch.setattr(demo_companies, "open_times", lambda *a, **k: calls.append(1) or real_open(*a, **k))
    monkeypatch.setattr(demo_companies, "load_profile", lambda *a, **k: reads.append(1) or real_load(*a, **k))
    demo_companies._plan.cache_clear()
    later = NOW_UTC + timedelta(days=3)
    for minutes in range(0, 60, 5):  # twelve rounds of the scheduler in one hour
        with db.new_session() as s:
            demo_companies.keep_fresh(s, settings, later + timedelta(minutes=minutes))
    assert len(calls) <= 1 and len(reads) <= 1
