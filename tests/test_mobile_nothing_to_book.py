"""«Записать» and «Окна» of the app straight after sign-up (joop/web/mobile.py).

The only people of a new business are the sign-up example, and nobody is booked to an example. So the app's picker of
free times said «На этот день свободного времени нет» for every day, and «Окна» was empty, with no word why and no
way on: the owner's first tap on «Записать» looked like a broken app. Found by running the app's own code against a
real server as a new owner would, 12 December 2026. The two answers now carry `why`."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.models import Business, PanelUser, Slot, Staff
from joop.security import hash_password
from joop.web import mobile as web_mobile
from joop.web.app import create_app

from .test_mobile import auth, sign_in

FORM = {"name": "Демо Стоматология", "niche": "dental", "phone": "+996700111222", "password": "demo-pass-123"}
THURSDAY, SUNDAY = "2026-11-05", "2026-11-08"  # the day after the tests' clock; the clinic's day off


def _why(c, h, day=THURSDAY) -> tuple[str, str]:
    slots = c.get(f"/api/mobile/slots?day={day}", headers=h).json()
    times = c.get(f"/api/mobile/schedule?day={day}", headers=h).json()
    assert (slots["why"] == "") == bool(slots["slots"]) or slots["why"] == ""  # a reason only when the day is empty
    return slots["why"], times["why"]


def test_a_new_business_is_told_why_there_is_nothing_to_book_into(engine, settings, rt):
    web_mobile._signups.clear()
    with TestClient(create_app(settings, rt, init=False)) as c:
        h = auth(c.post("/api/mobile/signup", json=FORM).json()["token"])
        people = c.get("/api/mobile/staff", headers=h).json()["staff"]
        assert people and all(p["example"] and p["free"] for p in people)  # the example has times, and they are not offered
        assert c.get(f"/api/mobile/slots?day={THURSDAY}", headers=h).json() == {"day": THURSDAY, "why": "example", "slots": []}
        assert c.get(f"/api/mobile/schedule?day={THURSDAY}", headers=h).json() == {"day": THURSDAY, "why": "example", "staff": []}

        # the example removed and nobody added yet
        assert c.post("/api/mobile/staff/example/delete", headers=h).status_code == 200
        assert _why(c, h) == ("nobody", "nobody")

        # the owner's own doctor, her times not opened yet: she is listed in «Окна» with no times
        me = next(p for p in c.post("/api/mobile/staff", headers=h, json={"name": "Асель Токтогулова"}).json()["staff"]
                  if p["name"] == "Асель Токтогулова")
        assert _why(c, h) == ("no_times", "no_times")
        assert [p["name"] for p in c.get(f"/api/mobile/schedule?day={THURSDAY}", headers=h).json()["staff"]] == ["Асель Токтогулова"]

        # times opened: a working day offers them, and a day off is simply an empty day again
        opened = c.post(f"/api/mobile/staff/{me['id']}/windows", headers=h, json={"days": 7, "step": 60, "start": "09:00", "end": "18:00"})
        assert opened.json()["created"] > 0
        day = c.get(f"/api/mobile/slots?day={THURSDAY}", headers=h).json()
        assert day["why"] == "" and day["slots"] and c.get(f"/api/mobile/schedule?day={THURSDAY}", headers=h).json()["why"] == ""
        assert _why(c, h, SUNDAY) == ("", "")
        assert c.get(f"/api/mobile/slots?day={SUNDAY}", headers=h).json()["slots"] == []


def test_every_time_taken_is_said_as_no_free_time_ahead_and_a_master_is_told_about_her_own(engine, settings, rt):
    web_mobile._signups.clear()
    with TestClient(create_app(settings, rt, init=False)) as c:
        signed = c.post("/api/mobile/signup", json=FORM).json()
        h, slug = auth(signed["token"]), signed["business"]["slug"]
        c.post("/api/mobile/staff/example/delete", headers=h)
        people = c.post("/api/mobile/staff", headers=h, json={"name": "Асель"}).json()["staff"]
        asel = next(p["id"] for p in people if p["name"] == "Асель")
        people = c.post("/api/mobile/staff", headers=h, json={"name": "Бакыт"}).json()["staff"]
        bakyt = next(p["id"] for p in people if p["name"] == "Бакыт")
        # one time for Асель on Thursday, and it is taken: nothing free ahead, though «Окна» has a time to show
        c.post(f"/api/mobile/staff/{asel}/windows", headers=h, json={"days": 1, "step": 60, "start": "09:00", "end": "10:00"})
        only = c.get(f"/api/mobile/slots?day={THURSDAY}", headers=h).json()["slots"]
        assert len(only) == 1
        assert c.post("/api/mobile/bookings", headers=h, json={"slot_id": only[0]["id"], "name": "Айгуль"}).status_code == 200
        assert c.get(f"/api/mobile/slots?day={THURSDAY}", headers=h).json()["why"] == "no_times"
        times = c.get(f"/api/mobile/schedule?day={THURSDAY}", headers=h).json()
        assert times["why"] == "" and [x["state"] for p in times["staff"] for x in p["slots"]] == ["booked"]
        assert c.get(f"/api/mobile/schedule?day={SUNDAY}", headers=h).json()["why"] == ""  # a time of any kind is ahead

        # Бакыт signs in with his own login: he sees his own times only, and he has none
        with db.new_session() as s:
            business_id = s.exec(select(Staff.business_id).where(Staff.id == bakyt)).one()
            s.add(PanelUser(business_id=business_id, name="Бакыт", login="bakyt", staff_id=bakyt,
                            password_hash=hash_password("master-pass-1")))
            s.commit()
        master = auth(sign_in(c, company=slug, password="master-pass-1", user="bakyt").json()["token"])
        assert c.get(f"/api/mobile/slots?day={THURSDAY}", headers=master).json() == {"day": THURSDAY, "why": "no_times", "slots": []}
        assert c.get(f"/api/mobile/schedule?day={THURSDAY}", headers=master).status_code == 403  # «Окна» is not a master's


def test_a_salon_on_altegio_is_not_told_there_is_no_time_ahead(business, settings, rt):
    """Joop holds a week of Altegio's free times (altegio.SYNC_DAYS). When that week is full, or the day asked is
    beyond it, «Впереди нет ни одного свободного времени» would be said of a salon whose Altegio has times from the
    eighth day on: the day's own «no free time» is all that is known. Found by the independent review of #424."""
    with db.new_session() as s:
        b = s.get(Business, business.id)
        b.altegio_location_id = 777
        s.add(b)
        for slot in s.exec(select(Slot).where(Slot.business_id == b.id)).all():
            s.delete(slot)  # what a sync of a fully booked week leaves
        s.commit()
    with TestClient(create_app(settings, rt, init=False)) as c:
        h = auth(sign_in(c).json()["token"])
        assert c.get("/api/mobile/me", headers=h).json()["people_label"] == ""  # the people are Altegio's
        for day in ("2026-11-05", "2026-11-14"):  # within the week Joop holds, and beyond it
            assert c.get(f"/api/mobile/slots?day={day}", headers=h).json() == {"day": day, "why": "", "slots": []}
            assert c.get(f"/api/mobile/schedule?day={day}", headers=h).json()["why"] == ""
