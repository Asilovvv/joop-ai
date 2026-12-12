"""render.yaml: the Blueprint that deploys the service to Render and redeploys each commit that passed CI."""

import re
from pathlib import Path

import yaml

from joop.config import settings_from_env

ROOT = Path(__file__).resolve().parent.parent


def test_the_blueprint_starts_the_server_ci_tests_and_deploys_only_green_commits(settings, rt, engine):
    from fastapi.testclient import TestClient

    from joop.web.app import create_app

    [service] = yaml.safe_load((ROOT / "render.yaml").read_text())["services"]
    assert (service["type"], service["runtime"], service["branch"]) == ("web", "python", "main")
    assert service["autoDeployTrigger"] == "checksPass"  # continuous delivery, but never of a red commit
    assert service["buildCommand"] == "pip install -r requirements.txt"
    start = service["startCommand"]
    assert "python -m joop serve --host 0.0.0.0 --port $PORT" in start
    assert start.startswith("PUBLIC_BASE_URL=${PUBLIC_BASE_URL:-$RENDER_EXTERNAL_URL} ")
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert c.get(service["healthCheckPath"]).json() == {"ok": True}
    env = {e["key"]: e for e in service["envVars"]}
    known = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", (ROOT / ".env.example").read_text(), re.M))
    assert set(env) - {"PYTHON_VERSION"} <= known  # every setting it names is one the server reads
    assert env["SESSION_SECRET"] == {"key": "SESSION_SECRET", "generateValue": True}
    assert env["OWNER_PASSWORD"] == {"key": "OWNER_PASSWORD", "generateValue": True}  # made by Render, never in the file
    # the free instance starts empty every time: it makes its own example companies, of spheres that exist
    from joop import demo_companies

    listed = [k.strip() for k in env["DEMO_COMPANIES"]["value"].split(",")]
    assert demo_companies.wanted(env["DEMO_COMPANIES"]["value"]) == listed and len(set(listed)) >= 5
    assert env["DEMO_PASSWORD"] == {"key": "DEMO_PASSWORD", "generateValue": True}  # the examples' login, never in the file
    tested = re.findall(r'python-version: \[(.*?)\]', (ROOT / ".github/workflows/tests.yml").read_text())[0]
    assert env["PYTHON_VERSION"]["value"].rsplit(".", 1)[0] in tested  # the Python that CI runs the tests on


def test_the_settings_the_blueprint_gives_are_read(monkeypatch):
    for key, value in {"SESSION_SECRET": "x" * 44, "SECURE_COOKIES": "1", "DATABASE_URL": "sqlite:///./joop.db",
                       "OWNER_PASSWORD": "founder-pass-1", "PUBLIC_BASE_URL": "https://joop-ai.onrender.com/"}.items():
        monkeypatch.setenv(key, value)
    s = settings_from_env()
    assert (s.secure_cookies, s.owner_password, s.public_base_url) == (True, "founder-pass-1", "https://joop-ai.onrender.com")
