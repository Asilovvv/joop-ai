"""Independent review of 7 Dec 2026: the holiday digest (#363) and the conflict check (#356), findings 6–8."""

from datetime import date, datetime, timedelta

from joop import db
from joop.models import Business


# --- the holiday digest and the conflict check (findings 6, 7, 8) -------------------------------------------------

def test_the_new_year_line_is_not_sent_again_on_1_january(business):
    from joop.holidays import digest_text, mark_hinted
    with db.new_session() as s:
        b = s.get(Business, business.id)
        first = digest_text(b, date(2026, 12, 17), "https://x")
        assert first and "31.12–07.01" in first
        assert b.holiday_hinted == ""  # not before delivery
        mark_hinted(b, date(2026, 12, 17))
        assert b.holiday_hinted == "2027-01-07"
        assert digest_text(b, date(2027, 1, 1), "https://x") is None  # the same break, seen from 1 January


def test_the_hint_is_kept_for_a_morning_with_someone_to_tell(business, rt):
    """Finding 8: the business was marked although no Telegram chat was linked, so the owner who linked one the next
    day never heard it."""
    from .test_scheduler import _run
    morning = datetime(2026, 12, 20, 2, 30)
    assert "holiday" in _run(business, rt, morning)
    with db.new_session() as s:
        b = s.get(Business, business.id)
        assert b.holiday_hinted == ""  # nobody to tell: not marked
        b.admin_chat_ids, b.last_digest_date = "-5001", ""
        s.add(b)
        s.commit()
    assert "holiday" in _run(business, rt, morning + timedelta(days=1))
    assert any(t.startswith("Скоро Новогодние каникулы") for _, t in rt.tg.sent)
    with db.new_session() as s:
        assert s.get(Business, business.id).holiday_hinted == "2027-01-07"


def test_hours_text_false_positives_of_the_review(business):
    from joop.conflicts import find

    def found(text, days_off="7"):
        with db.new_session() as s:
            b = s.get(Business, business.id)
            b.hours_text, b.days_off = text, days_off
            return [c.text for c in find(s, b)]

    assert found("Ежедневно, кроме воскресенья, 09:00–19:00") == []  # «кроме» names the day off
    assert found("09:00–19:00, с 1.01–7.01 не работаем") == []  # dates, not times
    assert found("31.12.2026–7.01.2027 не работаем, 09:00–19:00") == []
    assert "с 09:00 до 18:00" in found("9.00-18.00, вс выходной")[0]  # dotted times still read
    assert found("Ежедневно 09:00–19:00") and "без выходных" in found("Ежедневно 09:00–19:00")[0]
