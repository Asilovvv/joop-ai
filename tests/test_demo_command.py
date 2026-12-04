"""A demo on one computer, without a server (demo.command): the clinic is ready to be shown as the owner would make
it in the panel, the server listens on the Wi-Fi address so a phone opens the booking page from the QR code, and the
launcher keeps every secret out of command lines and out of the repository."""

import os
import shutil
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db, samples
from joop.__main__ import main
from joop.models import Booking, Business, Service, Slot
from joop.web.app import create_app

from .conftest import NOW_UTC

REPO = Path(__file__).resolve().parent.parent


def _clinic() -> Business:
    with db.new_session() as s:
        return s.exec(select(Business).where(Business.slug == "demo")).one()


def test_showcase_is_what_the_owner_does_in_the_panel_before_a_demo(engine, settings, rt):
    """«Это наши настоящие данные» and «Прайс онлайн» → page open, customers book themselves: without them the booking
    page of a fresh demo clinic shows no prices and the QR code leads to a closed page."""
    assert main(["create-business", "--slug", "demo", "--name", "Демо Стоматология", "--niche", "dental", "--demo",
                 "--showcase", "--password", "rehearsal-pass"]) == 0
    b = _clinic()
    assert b.example_ok and b.menu_enabled and b.page_booking
    assert b.address == "" and b.phone == ""  # the example's fictional contacts are cleared, never confirmed
    with db.new_session() as s:
        hidden = samples.hidden_from_customers(s, b, "web")
        assert not hidden.services and not hidden.staff
        assert s.exec(select(Slot).where(Slot.business_id == b.id)).first() is not None
        price = s.exec(select(Service).where(Service.business_id == b.id)).first().name
    with TestClient(create_app(settings, rt, init=False)) as c:
        page = c.get("/m/demo")
        assert page.status_code == 200 and price in page.text and "/m/demo/book" in page.text


def test_without_showcase_a_demo_clinic_is_still_an_example(engine):
    assert main(["create-business", "--slug", "demo", "--niche", "dental", "--demo", "--password", "rehearsal-pass"]) == 0
    b = _clinic()
    assert not b.example_ok and not b.menu_enabled and not b.page_booking


def test_dev_listens_where_it_is_told(engine, monkeypatch):
    """127.0.0.1 by default, as before; demo.command passes 0.0.0.0 so a phone in the same Wi-Fi reaches it."""
    assert main(["create-business", "--slug", "demo", "--niche", "dental", "--password", "rehearsal-pass"]) == 0
    heard = []
    monkeypatch.setattr("uvicorn.run", lambda app, host, port: heard.append((host, port)))
    monkeypatch.setattr("joop.channels.polling.TelegramPoller.start", lambda self: None)
    monkeypatch.setattr("joop.channels.polling.TelegramPoller.stop", lambda self: None)
    assert main(["dev", "--slug", "demo"]) == 0
    assert main(["dev", "--slug", "demo", "--host", "0.0.0.0", "--port", "8010"]) == 0
    assert heard == [("127.0.0.1", 8000), ("0.0.0.0", 8010)]


# --- the launcher itself --------------------------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _launch(folder: Path, **env) -> subprocess.CompletedProcess:
    """demo.command copied into an empty folder, run as a script would run it: no terminal, nothing installed."""
    clean = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(folder),
        "PYTHONPATH": str(REPO),
        "JOOP_PYTHON": sys.executable,
        "DEMO_PREPARE_ONLY": "1",
        "PORT": str(_free_port()),
        **env,
    }
    return subprocess.run(["bash", str(folder / "demo.command")], cwd=folder, env=clean, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=180)


@pytest.fixture
def folder(tmp_path):
    if shutil.which("bash") is None:
        pytest.skip("no bash")
    shutil.copy(REPO / "demo.command", tmp_path / "demo.command")
    return tmp_path


def _env_file(folder: Path) -> dict[str, str]:
    pairs = [line.split("=", 1) for line in (folder / ".env").read_text(encoding="utf-8").splitlines() if "=" in line]
    return {k.strip(): v.strip() for k, v in pairs if not k.strip().startswith("#")}


def test_launcher_prepares_the_clinic_once_and_keeps_secrets_out_of_sight(folder):
    first = _launch(folder, DEMO_PASSWORD="rehearsal-pass-12")
    assert first.returncode == 0, first.stdout + first.stderr
    assert "rehearsal-pass-12" not in first.stdout + first.stderr  # the password is never printed
    assert "/m/demo" in first.stdout and "Ключа модели нет" in first.stdout
    env = _env_file(folder)
    assert len(env["SESSION_SECRET"]) >= 32 and env["OWNER_PASSWORD"] == "rehearsal-pass-12"
    assert stat.S_IMODE((folder / ".env").stat().st_mode) == 0o600  # passwords and the model key: the owner only

    db.set_engine(db.make_engine(f"sqlite:///{folder / 'joop.db'}"))
    try:
        b = _clinic()
        assert b.example_ok and b.menu_enabled and b.page_booking
        with db.new_session() as s:
            s.add(Booking(business_id=b.id, slot_id=None, customer_name="Айбек", customer_phone="+996555123456",
                          service="приём", start=NOW_UTC, status="booked"))
            s.commit()
    finally:
        db._engine.dispose()
        db.set_engine(None)

    again = _launch(folder)  # a second run: no password needed, the clinic and its bookings stay
    assert again.returncode == 0, again.stdout + again.stderr
    assert _env_file(folder)["SESSION_SECRET"] == env["SESSION_SECRET"]  # panel logins survive a restart
    db.set_engine(db.make_engine(f"sqlite:///{folder / 'joop.db'}"))
    try:
        with db.new_session() as s:
            assert len(s.exec(select(Business)).all()) == 1
            assert len(s.exec(select(Booking)).all()) == 1
    finally:
        db._engine.dispose()
        db.set_engine(None)


def test_launcher_refuses_a_short_password_and_a_busy_port(folder):
    short = _launch(folder, DEMO_PASSWORD="short")
    assert short.returncode == 1 and "короче 12 символов" in short.stdout
    assert not (folder / "joop.db").exists() or "OWNER_PASSWORD" not in _env_file(folder)

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        taken = _launch(folder, DEMO_PASSWORD="rehearsal-pass-12", PORT=str(port))
    assert taken.returncode == 1 and f"Порт {port} занят" in taken.stdout


def test_launcher_never_listens_on_plain_http_with_a_servers_settings(folder):
    """A .env copied from a server says SECURE_COOKIES=true and an https address: over plain http the panel login
    would then never stick, and links and QR codes would point at the server instead of this computer."""
    (folder / ".env").write_text("SECURE_COOKIES=true\nPUBLIC_BASE_URL=https://joop.example.kg\n", encoding="utf-8")
    done = _launch(folder, DEMO_PASSWORD="rehearsal-pass-12")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "joop.example.kg" not in done.stdout
    script = (REPO / "demo.command").read_text(encoding="utf-8")
    assert 'export SECURE_COOKIES=false PUBLIC_BASE_URL=""' in script


def test_a_gemini_key_is_taken_with_its_provider(folder):
    """The free Gemini key is the live AI of a show when the Anthropic balance is empty: pasted where the launcher
    asks for the key, it must set up the provider it belongs to (as deploy/setup.sh does), not stand in for an
    Anthropic key. A key pasted later for the other provider replaces the first, provider and model too."""
    unreachable = {"HTTPS_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}  # the check fails at once
    gemini = "AIza" + "g" * 35
    run = _launch(folder, DEMO_PASSWORD="rehearsal-pass-12", DEMO_MODEL_KEY=gemini, **unreachable)
    assert run.returncode == 0, run.stdout + run.stderr
    assert gemini not in run.stdout + run.stderr  # the key is never printed
    assert "Ключ Google Gemini" in run.stdout and "Модель НЕ отвечает" in run.stdout
    env = _env_file(folder)
    assert env["LLM_PROVIDER"] == "openai" and env["LLM_API_KEY"] == gemini and env["JOOP_MODEL"] == "gemini-3.6-flash"
    assert env["LLM_BASE_URL"] == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert "ANTHROPIC_API_KEY" not in env and stat.S_IMODE((folder / ".env").stat().st_mode) == 0o600

    put = subprocess.run(["bash", "-c", f'PY="{sys.executable}"; eval "$(sed -n "/^put_key()/,/^}}/p" demo.command)"; '
                                        'printf %s sk-ant-api03-replacement | put_key'],
                         cwd=folder, capture_output=True, text=True, timeout=60)
    assert put.returncode == 0 and "Ключ Anthropic" in put.stdout, put.stderr
    env = _env_file(folder)
    assert env["ANTHROPIC_API_KEY"] == "sk-ant-api03-replacement"
    assert not {"LLM_PROVIDER", "LLM_BASE_URL", "LLM_API_KEY", "JOOP_MODEL"} & set(env)  # Anthropic with its default model
    assert env["SESSION_SECRET"] and env["OWNER_PASSWORD"]  # the rest of the file is kept
