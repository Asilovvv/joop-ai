"""Independent review of 9 Dec 2026 on #386-#397, findings 4, 8 and 9: «запись» where nothing is booked.

An event agency's or a taxi's owner was told «Новая заявка на запись», «записей через ИИ 0», «заявок на запись»; the
requests page chipped every request «запись»; the example card and the launch step said «порядок записи» while the
settings field said «Порядок работы с заявкой»; a yurt camp was told to «забронируйте номер», and in Kyrgyz its price
list kept its Russian name."""

from datetime import timedelta

from fastapi.testclient import TestClient

from joop import db
from joop.agent.engine import handle_incoming
from joop.agent.llm import AgentReply
from joop.channels.base import IncomingMessage
from joop.checklist_ky import CATALOG_KY
from joop.models import Business
from joop.niches import POLICY_WORDS, all_packs, get_pack
from joop.presets import create_business
from joop.scheduler import digest_text, weekly_report_text
from joop.web.app import POLICY_LABEL, create_app

from .conftest import NOW_UTC, FakeLLM
from .test_web import csrf_of

REQUEST = {"slot_id": None, "name": "Айбек", "phone": "0555123456", "service": "Ведущий Азамат, той",
           "preferred_time": "15 июня", "party_size": 0}


def make(slug, niche):
    with db.new_session() as s:
        b = create_business(s, slug=slug, name=slug, password=f"{slug}-pass-1", niche=niche, demo=True, now_utc=NOW_UTC)
        b.example_ok = True
        s.commit()
        return b.id


def say(business_id, text, reply, chat="c1"):
    with db.new_session() as s:
        out = handle_incoming(s, s.get(Business, business_id), IncomingMessage("telegram", chat, "text", text, "", chat),
                              lambda: FakeLLM([reply]), NOW_UTC)
        s.commit()
        return out


def logged_in(c, slug):
    c.post("/login", data={"slug": slug, "password": f"{slug}-pass-1", "csrf": csrf_of(c.get("/login").text)})


def test_the_owner_hears_of_a_request_not_a_booking_where_nothing_is_booked(engine):
    toi, dental = make("toi", "events"), make("dent", "dental")
    event = say(toi, "Нужен ведущий на той 15 июня. Айбек, 0555 123 456", AgentReply("Передала заявку.", booking=REQUEST))
    visit = say(dental, "Хочу на чистку, перезвоните. Айбек, 0555 123 456",
                AgentReply("Передала заявку.", booking={**REQUEST, "service": "Чистка"}))
    first = event.admin_notes[0].split("\n")[0]
    assert first.startswith("Новая заявка") and "на запись" not in first and "Заявка: Ведущий Азамат, той" in event.admin_notes[0]
    assert visit.admin_notes[0].startswith("Новая заявка на запись")  # a clinic books visits, as before
    later = NOW_UTC + timedelta(hours=1)
    with db.new_session() as s:
        week, day = weekly_report_text(s, s.get(Business, toi), later), digest_text(s, s.get(Business, toi), later)
        dental_day = digest_text(s, s.get(Business, dental), later)
    assert "Оформил: заявок 1." in week and "на запись" not in week
    assert "заявок через ИИ 1, " in day and "записей" not in day
    assert "записей через ИИ 0 " in dental_day  # its request is no visit yet; the clinic's digest is as it was


def test_a_taxi_digest_counts_its_trips_as_requests(engine):
    taxi = make("taxi", "taxi")
    say(taxi, "Завтра в 6 в аэропорт. Айдана, 0555 343 435",
        AgentReply("Записала заявку.", lead={"name": "Айдана", "phone": "0555343435", "details": "мкр Джал → аэропорт, 06:00"}))
    with db.new_session() as s:
        day = digest_text(s, s.get(Business, taxi), NOW_UTC + timedelta(hours=1))
    assert "заявок через ИИ 1, " in day and "записей" not in day


def test_the_requests_page_chips_a_request_by_what_the_business_does(settings, rt, engine):
    toi, dental = make("toi", "events"), make("dent", "dental")
    say(toi, "Нужен ведущий на той 15 июня. Айбек, 0555 123 456", AgentReply("Передала заявку.", booking=REQUEST))
    say(dental, "Хочу на чистку, перезвоните. Айбек, 0555 123 456", AgentReply("Передала.", booking={**REQUEST, "service": "Чистка"}))
    with TestClient(create_app(settings, rt, init=False)) as c:
        logged_in(c, "toi")
        assert '<span class="chip ok">заявка</span> Заявка: Ведущий Азамат' in c.get("/panel/leads").text
        c.cookies.clear()
        logged_in(c, "dent")
        assert '<span class="chip ok">запись</span> Заявка на запись: Чистка' in c.get("/panel/leads").text


def test_the_example_card_and_the_launch_step_name_the_rules_as_the_settings_do(settings, rt, engine):
    for key in POLICY_WORDS:
        assert POLICY_LABEL[key].lower().startswith(POLICY_WORDS[key] + " (")
    for slug, niche in (("toi", "events"), ("taxi", "taxi"), ("market", "grocery"), ("sonkul", "yurts"), ("lab", "lab")):
        with db.new_session() as s:  # the sign-up example's rules, not yet the owner's
            create_business(s, slug=slug, name=slug, password=f"{slug}-pass-1", niche=niche, demo=True, now_utc=NOW_UTC)
            s.commit()
        word = get_pack(niche).policy_word
        with TestClient(create_app(settings, rt, init=False)) as c:
            logged_in(c, slug)
            dash, setup = c.get("/panel").text, c.get("/panel/setup").text
        assert word in dash and f"{word} (сейчас из примера" in setup, niche
        assert ("порядок записи" in dash) == (niche == "lab"), niche  # a laboratory books visits: its word stays


def test_a_yurt_camp_is_told_to_book_a_yurt_in_both_languages(settings, rt, engine):
    assert not [p.catalog_label for p in all_packs().values() if p.catalog_label not in CATALOG_KY]
    make("sonkul", "yurts")
    with TestClient(create_app(settings, rt, init=False)) as c:
        logged_in(c, "sonkul")
        setup = c.get("/panel/setup").text
        token = c.post("/api/mobile/login", json={"company": "sonkul", "password": "sonkul-pass-1", "user": ""}).json()["token"]
        steps = c.get("/api/mobile/setup", headers={"Authorization": f"Bearer {token}", "Accept-Language": "ky"}).json()["steps"]
    ky = {x["key"]: (x["title"], x["hint"]) for x in steps}
    assert "забронируйте юрту" in setup and "забронируйте номер" not in setup
    assert ky["prices"][0].startswith("Боз үйлөр жана баалар: ") and "боз үй брондоңуз" in ky["try"][1]
