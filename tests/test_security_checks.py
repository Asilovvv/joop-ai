"""What the security scan in CI (.github/workflows/security.yml) relies on: each finding marked as reviewed in the
code («# nosec») has its reason proven here, and the files the scan reads are in the repository."""

import time
from pathlib import Path

import yaml

from joop.billing import fp_parse_response
from joop.stories import mark
from joop.web.menu import qr_svg

ROOT = Path(__file__).resolve().parent.parent
BOMB = ('<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaaaaaaaa">'
        + "".join(f'<!ENTITY {chr(98 + i)} "{("&" + chr(97 + i) + ";") * 10}">' for i in range(9))
        + "]><response><pg_status>&j;</pg_status></response>")


def test_a_payment_answer_with_entities_is_not_parsed_at_all():
    assert fp_parse_response("<response><pg_status>ok</pg_status><pg_payment_id>7</pg_payment_id></response>") == {
        "pg_status": "ok", "pg_payment_id": "7"}
    started = time.monotonic()
    assert fp_parse_response(BOMB) == {}  # ten entities, each ten of the one before: a billion characters if expanded
    assert fp_parse_response('<!doctype r [<!entity x "y">]><r>&x;</r>') == {}
    assert time.monotonic() - started < 1


def test_what_is_marked_safe_to_show_as_markup_is_escaped():
    svg = qr_svg('https://joop.example/m/a"><script>alert(1)</script>')
    assert "<script>" not in svg and "&lt;script&gt;" in svg  # the QR code's <title> carries the address
    story = str(mark("<b>цена</b> [[1 200 сом]] {{сегодня}}"))
    assert story == '&lt;b&gt;цена&lt;/b&gt; <i class="r">1 200 сом</i> <i class="w">сегодня</i>'


def test_the_scan_checks_dependencies_code_and_secrets_on_every_push():
    flow = yaml.safe_load((ROOT / ".github/workflows/security.yml").read_text())
    steps = " ".join(str(step.get("run", "")) for job in flow["jobs"].values() for step in job["steps"])
    assert "pip-audit -r requirements.txt" in steps and "bandit -r joop -ll" in steps and "scripts/check_secrets.py" in steps
    assert {"push", "pull_request", "schedule"} <= set(flow[True])  # YAML reads the key «on» as True
    assert (ROOT / ".secrets.baseline").exists() and (ROOT / "scripts/check_secrets.py").exists()
