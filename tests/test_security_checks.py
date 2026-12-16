"""What the security scan in CI (.github/workflows/security.yml) relies on: each finding marked as reviewed in the
code («# nosec») has its reason proven here, and the files the scan reads are in the repository."""

import importlib.util
import json
import time
from pathlib import Path

import pytest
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


# --- scripts/check_secrets.py: a provider's key anywhere in the repository -------------------------------------
# Found by the independent review of 15 Dec: the check never read tests/, so a real key pasted into a test passed CI.


def secrets_check():
    spec = importlib.util.spec_from_file_location("check_secrets", ROOT / "scripts/check_secrets.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Put together here, so this file itself holds nothing with the shape of a key.
SAMPLES = {
    "Anthropic API key": "sk-" + "ant-api03-" + "aB3_" * 20,
    "OpenAI-style API key": "sk-" + "proj-" + "aB3d" * 12,
    "Google API key": "AI" + "za" + "Sy" + "aB3-_" * 6 + "xyz",
    "Telegram bot token": "1234567890" + ":" + "AAH" + "aB3-_" * 6 + "xy",
    "Meta access token": "EA" + "AG" + "aB3d" * 20,
    "GitHub token": "gh" + "p_" + "aB3d" * 9,
    "Render API key": "rn" + "d_" + "aB3d" * 8,
    "Private key": "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
    "Instagram access token": "IG" + "AA" + "aB3d_" * 30,
}


@pytest.mark.parametrize("kind", sorted(SAMPLES))
def test_a_key_of_a_service_the_project_uses_is_known_by_its_shape(kind):
    check = secrets_check()
    assert set(SAMPLES) == set(check.SHAPES)
    for text in (f'KEY = "{SAMPLES[kind]}"', f"token: {SAMPLES[kind]}", f"первая строка\n- вставьте {SAMPLES[kind]} сюда\n"):
        assert [(k, s) for _, k, s in check.shapes_in(text)] == [(kind, SAMPLES[kind])], text
    assert check.shapes_in(f"x\ny {SAMPLES[kind]}")[0][0] == 2  # the line it is on


def test_made_up_passwords_and_ordinary_text_are_not_keys():
    check = secrets_check()
    ordinary = [
        'password="long-password"', "OWNER_PASSWORD=founder-pass-123", 'BOT_TOKEN = "123456789:" + "A" * 35',
        '"123:TEST"', "sk-ant-", "https://t.me/joop_demo_bot?start=b12_0123456789abcdef", "Пт 06.11 12:00: 2 гостя",
        "sha256:" + "ab12" * 16, "1234567890:short", "task-" + "a" * 40, "EAAEAA", "rnd_short",
        "-----BEGIN CERTIFICATE-----", "+996555123456:" + "x" * 10,
    ]
    for text in ordinary:
        assert check.shapes_in(text) == [], text


def test_a_key_is_found_in_the_tests_folder_too_and_a_recorded_string_is_not_reported(tmp_path, monkeypatch):
    check = secrets_check()
    (tmp_path / "tests").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "tests/test_new.py").write_text(f'KEY = "{SAMPLES["Anthropic API key"]}"\npassword = "pass-12345"\n', encoding="utf-8")
    (tmp_path / "docs/setup.md").write_text(f"Токен бота: {SAMPLES['Telegram bot token']}\n", encoding="utf-8")
    (tmp_path / "picture.png").write_bytes(b"\x89PNG\x00\xff\xfe")  # not text: nothing to read, no failure
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(check, "BASELINE", tmp_path / ".secrets.baseline")
    found = check.found_shapes(["docs/setup.md", "picture.png", "tests/test_new.py", "gone.txt"])
    assert {name: [(s["type"], s["line_number"]) for s in items] for name, items in found.items()} == {
        "docs/setup.md": [("Telegram bot token", 1)], "tests/test_new.py": [("Anthropic API key", 1)]}
    assert check.known() == set()
    # the same form detect-secrets writes: one baseline holds both readings
    (tmp_path / ".secrets.baseline").write_text(json.dumps({"results": {
        "docs/setup.md": [{"type": s["type"], "hashed_secret": s["hashed_secret"]} for s in found["docs/setup.md"]]}}), encoding="utf-8")
    new = [(name, s["type"]) for name, items in found.items() for s in items if (name, s["hashed_secret"]) not in check.known()]
    assert new == [("tests/test_new.py", "Anthropic API key")]


def test_no_file_of_the_repository_holds_a_key_of_a_service():
    """The whole repository, the tests and the docs too, on every run of the tests and not only in the security job."""
    check = secrets_check()
    names = check.files()
    assert "tests/test_security_checks.py" in names and "scripts/check_secrets.py" in names and ".secrets.baseline" not in names
    unknown = [(name, s["line_number"], s["type"]) for name, items in check.found_shapes(names).items() for s in items
               if (name, s["hashed_secret"]) not in check.known()]
    assert unknown == [], "a string with the shape of a real key: take it out, and revoke the key if it was real"


def test_a_token_in_a_bot_api_address_and_a_key_in_a_windows_1251_file(tmp_path, monkeypatch):
    """Found by the independent review of 16 Dec: a Telegram token right after «/bot» in an address (the form the
    Bot API is called with) was not found, nor anything in a text that is not UTF-8."""
    check = secrets_check()
    token = SAMPLES["Telegram bot token"]
    assert [kind for _, kind, _ in check.shapes_in(f"curl https://api.telegram.org/bot{token}/getMe")] == ["Telegram bot token"]
    assert check.shapes_in("https://t.me/joop_demo_bot?start=b12_0123456789abcdef") == []
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/export.csv").write_bytes(f"Настройки бота;{token}\n".encode("cp1251"))
    (tmp_path / "picture.png").write_bytes(b"\x89PNG\x00" + token.encode())  # a binary file is passed over
    monkeypatch.setattr(check, "ROOT", tmp_path)
    found = check.found_shapes(["docs/export.csv", "picture.png"])
    assert [(name, s["type"]) for name, items in found.items() for s in items] == [("docs/export.csv", "Telegram bot token")]


def test_a_key_in_a_utf16_file_or_a_percent_encoded_address(tmp_path, monkeypatch):
    """The second review of 16 Dec: a file with a zero byte in its first 8 KB was taken for a picture, so a UTF-16
    text (Excel's «Юникод-текст», PowerShell's `>`) was never read; and …/bot<id>%3A<secret>/getMe has no «:»."""
    check = secrets_check()
    token, ig = SAMPLES["Telegram bot token"], SAMPLES["Instagram access token"]
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/bom.txt").write_bytes(f"Токен бота: {token}\r\n".encode("utf-16"))  # with its byte-order mark
    (tmp_path / "docs/le.txt").write_bytes(f"token={ig}\n".encode("utf-16-le"))  # without one
    (tmp_path / "docs/log.txt").write_text("GET https%3A%2F%2Fapi.telegram.org%2Fbot" + token.replace(":", "%3A") + "%2FgetMe\n")
    (tmp_path / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + token.encode())
    monkeypatch.setattr(check, "ROOT", tmp_path)
    found = check.found_shapes(["docs/bom.txt", "docs/le.txt", "docs/log.txt", "picture.png"])
    assert {(name, s["type"], s["line_number"]) for name, items in found.items() for s in items} == {
        ("docs/bom.txt", "Telegram bot token", 1), ("docs/le.txt", "Instagram access token", 1),
        ("docs/log.txt", "Telegram bot token", 1)}



def test_a_russian_utf16_text_without_a_byte_order_mark_and_a_pgp_key(tmp_path, monkeypatch):
    """The review of 16 Dec after #459: in UTF-16 a Cyrillic letter's high byte is 4, not 0, so a mostly Russian text
    without a byte-order mark was taken for a picture; and an armored PGP private key block had no shape."""
    check = secrets_check()
    token = SAMPLES["Telegram bot token"]
    russian = f"Настройки бота для салона красоты «Айгерим» на проспекте Чуй, токен ниже\r\n{token}\r\n" * 3
    pgp = "-----BEGIN " + "PGP PRIVATE KEY BLOCK-----"
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/ru_le.csv").write_bytes(russian.encode("utf-16-le"))
    (tmp_path / "docs/ru_be.txt").write_bytes(russian.encode("utf-16-be"))
    (tmp_path / "docs/key.asc").write_text(f"{pgp}\n\nlQOYBF...\n")
    (tmp_path / "photo.jpg").write_bytes(bytes(range(256)) * 8 + token.encode())  # every byte value: not a text
    monkeypatch.setattr(check, "ROOT", tmp_path)
    found = check.found_shapes(["docs/ru_le.csv", "docs/ru_be.txt", "docs/key.asc", "photo.jpg"])
    assert {(name, s["type"], s["line_number"]) for name, items in found.items() for s in items} == {
        *((name, "Telegram bot token", line) for name in ("docs/ru_le.csv", "docs/ru_be.txt") for line in (2, 4, 6)),
        ("docs/key.asc", "Private key", 1)}
    assert [k for _, k, _ in check.shapes_in("-----BEGIN " + "RSA PRIVATE KEY-----")] == ["Private key"]
