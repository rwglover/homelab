from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main, pki, proxmox
from app.settings import Settings, load_settings

from .helpers import NOW

REPO_TARGETS = Path(__file__).resolve().parent.parent / "targets.toml"


def fake_results():
    crls = [
        pki.CrlStatus(name="Root CA CRL", url="http://x/root.crl", state="warn",
                      hours_left=1200, next_update=NOW + timedelta(hours=1200), revoked_count=0),
        pki.CrlStatus(name="Issuing CA delta CRL", url="http://x/d.crl", state="error",
                      error="404 Not Found"),
    ]
    certs = [
        pki.CertStatus(name="fw01 web UI", endpoint="172.20.10.1:443", state="ok",
                       days_left=600, not_after=NOW + timedelta(days=600),
                       issuer="CN=RWG Issuing CA 01"),
    ]
    return crls, certs


@pytest.fixture
def client(monkeypatch):
    async def fake_check_all(crls, certs):
        return fake_results()

    monkeypatch.setattr(pki, "check_all", fake_check_all)
    app = main.create_app(Settings())
    return TestClient(app)


def test_healthz(client):
    assert client.get("/healthz").json() == {"ok": True}


def test_index_renders_cards(client):
    r = client.get("/", headers={"X-Portal-User": "t2-rglover"})
    assert r.status_code == 200
    html = r.text
    assert "Root CA CRL" in html
    assert "50.0 days" in html
    assert "404 Not Found" in html
    assert "fw01 web UI" in html
    assert "Not configured yet" in html
    assert "Signed in: t2-rglover" in html
    assert "/static/htmx.min.js" in html
    assert "cdn." not in html and "unpkg" not in html  # no outside scripts


def test_user_header_is_escaped(client):
    r = client.get("/", headers={"X-Portal-User": "<script>x</script>"})
    assert "<script>x</script>" not in r.text


def test_api_status_overall_is_worst(client):
    data = client.get("/api/status").json()
    assert data["overall"] == "error"
    assert data["proxmox"]["configured"] is False
    assert len(data["crls"]) == 2


def test_static_htmx_served(client):
    r = client.get("/static/htmx.min.js")
    assert r.status_code == 200 and "htmx" in r.text


def test_no_api_docs(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_worst():
    assert main.worst([]) == "ok"
    assert main.worst(["ok", "warn"]) == "warn"
    assert main.worst(["warn", "crit", "error"]) == "crit"


def test_repo_targets_file_loads():
    s = load_settings({"PORTAL_TARGETS": str(REPO_TARGETS)})
    names = [c.name for c in s.crls]
    assert names == ["Root CA CRL", "Issuing CA base CRL", "Issuing CA delta CRL"]
    assert {c.port for c in s.certs} == {443, 8006, 636}
    assert s.proxmox is None


def test_proxmox_settings_from_env():
    s = load_settings({
        "PORTAL_TARGETS": str(REPO_TARGETS),
        "PVE_TOKEN_ID": "portal@pve!readonly",
        "PVE_TOKEN_SECRET": "abc",
        "PVE_BASE_URL": "https://pve01.lab.rwglover.com:8006/",
    })
    assert s.proxmox.base_url == "https://pve01.lab.rwglover.com:8006"
    assert proxmox.not_configured().configured is False


def test_tiles_summarise_root_crl_and_soonest_cert():
    crls, certs = fake_results()
    tiles = main.tiles(crls, certs, proxmox.not_configured())
    assert tiles[0] == {"value": 50, "label": "Days to root CRL expiry", "state": "warn"}
    assert tiles[1] == {"value": 600, "label": "Days to next cert expiry", "state": "ok"}
    assert tiles[2]["label"] == "Proxmox"


def test_fonts_are_local(client):
    css = client.get("/static/style.css").text
    assert "fonts.googleapis" not in css and "fonts.gstatic" not in css
    r = client.get("/static/fonts/ibm-plex-sans-latin-400-normal.woff2")
    assert r.status_code == 200 and len(r.content) > 1000


def test_favicon(client):
    html = client.get("/").text
    assert 'rel="icon" href="/static/favicon.svg"' in html
    assert client.get("/static/favicon.svg").status_code == 200
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert client.get("/static/apple-touch-icon.png").status_code == 200
