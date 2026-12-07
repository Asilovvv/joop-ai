"""Public holidays (joop/holidays.py): the hint two weeks before, closed in one click."""

from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient

from joop import db, timeutil
from joop.holidays import BREAKS, upcoming
from joop.models import Business, PanelUser
from joop.security import hash_password
from joop.web.app import create_app

from .test_mobile import auth, sign_in
from .test_web import client, csrf_of, login  # noqa: F401 - the client fixture


def test_new_year_is_offered_with_31_december():
    found = upcoming(date(2026, 12, 20), "", "7")
    assert found is not None and found.typed == "31.12–07.01" and found.name == "Новогодние каникулы и Рождество"
    assert upcoming(date(2026, 12, 16), "", "7") is None  # 15 days early: not yet
    assert upcoming(date(2027, 1, 2), "", "7") is None  # already begun: no hint
    assert upcoming(date(2026, 12, 20), "2026-12-31,2027-01-01,2027-01-02,2027-01-03,2027-01-04,2027-01-05,2027-01-06,2027-01-07", "7") is None
    assert upcoming(date(2027, 1, 20), "", "7").typed == "27.01"  # the election day
    assert upcoming(date(2027, 8, 20), "", "7").typed == "31.08"  # Tuesday 31 Aug is a working day for this business
    assert upcoming(date(2027, 8, 20), "", "2") is None  # Tuesday is already its day off


def test_every_listed_break_is_a_real_date_range():
    for year, breaks in BREAKS.items():
        for b in breaks:
            assert b.first.year == year and b.first <= b.last and (b.last - b.first).days < 10


def _freeze(monkeypatch, day: date):
    monkeypatch.setattr(timeutil, "clock", lambda: datetime(day.year, day.month, day.day, 6, 0, tzinfo=timezone.utc))


def test_the_panel_closes_them_in_one_click(client, business, monkeypatch):
    _freeze(monkeypatch, date(2026, 12, 20))
    login(client)
    page = client.get("/panel").text
    assert "Скоро Новогодние каникулы и Рождество: 31.12–07.01" in page
    r = client.post("/panel/settings/close-holiday", data={"csrf": csrf_of(page), "first": "2026-12-31"})
    assert "Закрыто: Новогодние каникулы и Рождество, 31.12–07.01" in r.text
    assert "Скоро Новогодние" not in r.text
    with db.new_session() as s:
        assert s.get(Business, business.id).closed_dates.startswith("2026-12-31,2027-01-01")
    assert 'value="31.12.2026–07.01.2027"' in client.get("/panel/settings").text


def test_the_app_gets_the_hint_for_the_owner_only(settings, rt, business, monkeypatch):
    _freeze(monkeypatch, date(2026, 12, 20))
    with TestClient(create_app(settings, rt, init=False)) as c:
        owner = auth(sign_in(c).json()["token"])
        assert c.get("/api/mobile/summary", headers=owner).json()["holiday"] == {
            "name": "Новогодние каникулы и Рождество", "dates": "31.12–07.01"}
        ky = c.get("/api/mobile/summary", headers={**owner, "Accept-Language": "ky"}).json()["holiday"]
        assert ky["name"] == "Жаңы жылдык каникул жана Рождество"
        with db.new_session() as s:
            s.add(PanelUser(business_id=business.id, name="Айгерим", login="aigerim", password_hash=hash_password("staff-pass-1")))
            s.commit()
        staff = auth(sign_in(c, user="aigerim", password="staff-pass-1").json()["token"])
        assert c.get("/api/mobile/summary", headers=staff).json()["holiday"] is None


def test_the_morning_digest_says_it_once_per_break(business, rt):
    from .test_scheduler import _run
    with db.new_session() as s:
        s.get(Business, business.id).admin_chat_ids = "-5001"
        s.commit()
    morning = datetime(2026, 12, 20, 2, 30)  # 08:30 in Bishkek, 11 days before 31 December
    report = _run(business, rt, morning)
    assert report["holiday"] is True
    text = next(t for _, t in rt.tg.sent if t.startswith("Скоро Новогодние каникулы и Рождество: 31.12–07.01"))
    assert "«Закрыть эти дни»" in text
    sent = len(rt.tg.sent)
    with db.new_session() as s:
        assert s.get(Business, business.id).holiday_hinted == "2027-01-07"
        s.get(Business, business.id).last_digest_date = ""
        s.commit()
    assert "holiday" not in _run(business, rt, morning + timedelta(days=1))  # the next morning: not again
    assert not any(t.startswith("Скоро") for _, t in rt.tg.sent[sent:])
