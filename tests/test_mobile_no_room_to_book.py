"""«Забронировать» of the app straight after sign-up: a hotel, a car hire, a banquet hall (joop/web/mobile.py).

The rooms (cars, halls) of a new business are the sign-up example, and nobody is booked into an example. So the app's
list of rooms came back empty and «Забронировать» said «На эти даты свободных нет» for any dates, with no word why and
no way on: the wall «Записать» had (tests/test_mobile_nothing_to_book.py), in the other kind of booking. Found by the
same rehearsal — the app's own code against a real server — as a new hotel, 15 December 2026. The answer carries `why`."""

from fastapi.testclient import TestClient

from joop.web import mobile as web_mobile
from joop.web.app import create_app

from .test_mobile import auth

D1, D2 = "2026-11-06", "2026-11-08"  # two nights, from the day after tomorrow of the tests' clock


def _signed_up(c, name: str, niche: str, phone: str) -> dict:
    form = {"name": name, "niche": niche, "phone": phone, "password": "demo-pass-123"}
    return auth(c.post("/api/mobile/signup", json=form).json()["token"])


def _rooms(c, h, dates: str = f"check_in={D1}&check_out={D2}") -> dict:
    return c.get(f"/api/mobile/stays/rooms?{dates}", headers=h).json()


def test_a_new_hotel_is_told_why_there_is_no_room_to_book(engine, settings, rt):
    web_mobile._signups.clear()
    with TestClient(create_app(settings, rt, init=False)) as c:
        h = _signed_up(c, "Демо Отель", "hotel", "+996700111301")
        listed = c.get("/api/mobile/staff", headers=h).json()["staff"]
        assert listed and all(room["example"] for room in listed)  # the example's rooms are there, and are not offered
        assert _rooms(c, h) == {"why": "example", "rooms": []}
        assert _rooms(c, h, f"check_in={D2}&check_out=2026-11-20") == {"why": "example", "rooms": []}  # whatever the dates

        # the example removed and nothing written yet
        assert c.post("/api/mobile/staff/example/delete", headers=h).status_code == 200
        assert _rooms(c, h) == {"why": "nobody", "rooms": []}

        # the owner's own room: listed with how many are free, and no reason to give
        added = c.post("/api/mobile/staff", headers=h, json={"name": "Люкс", "capacity": 2, "group_size": 1})
        assert added.status_code == 200
        own = _rooms(c, h)
        assert own["why"] == "" and [(r["name"], r["capacity"], r["free"]) for r in own["rooms"]] == [("Люкс", 2, 1)]

        # booked for these nights: a full hotel is the dates' matter, the room is still there to see
        stay = {"room_id": own["rooms"][0]["id"], "check_in": D1, "check_out": D2, "guests": 2, "name": "Айгуль", "phone": "0700 000 001"}
        assert c.post("/api/mobile/stays", headers=h, json=stay).status_code == 200
        full = _rooms(c, h)
        assert full["why"] == "" and [(r["name"], r["free"]) for r in full["rooms"]] == [("Люкс", 0)]
        assert c.get("/api/mobile/stays/rooms?check_in=x", headers=h).status_code == 400  # wrong dates are still wrong dates


def test_an_own_room_beside_the_example_is_offered_alone_and_a_hall_and_a_car_hire_are_told_too(engine, settings, rt):
    web_mobile._signups.clear()
    with TestClient(create_app(settings, rt, init=False)) as c:
        h = _signed_up(c, "Демо Отель", "hotel", "+996700111301")
        assert c.post("/api/mobile/staff", headers=h, json={"name": "Люкс", "capacity": 2, "group_size": 3}).status_code == 200
        beside = _rooms(c, h)  # the example is still in the section: only the owner's room can be booked
        assert beside["why"] == "" and [(r["name"], r["free"]) for r in beside["rooms"]] == [("Люкс", 3)]

        hall = _signed_up(c, "Демо Зал", "banquet", "+996700111302")
        assert _rooms(c, hall, f"check_in={D1}") == {"why": "example", "rooms": []}  # a hall is booked for a date
        cars = _signed_up(c, "Демо Прокат", "carrental", "+996700111303")
        assert _rooms(c, cars) == {"why": "example", "rooms": []}
