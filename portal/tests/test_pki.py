import ssl
import threading
from datetime import timedelta

import httpx
import pytest
import respx
from cryptography.hazmat.primitives import serialization

from app import pki
from app.settings import CertTarget, CrlTarget

from .helpers import NOW, make_cert, make_crl

BASE = CrlTarget("Issuing CA base CRL", "http://ca01.test/CertEnroll/base.crl", 48, 12)
ROOT = CrlTarget("Root CA CRL", "http://ca01.test/CertEnroll/root.crl", 1440, 720)


@pytest.mark.parametrize(
    ("left", "expected"),
    [(None, "error"), (-1, "crit"), (0, "crit"), (5, "crit"), (12, "crit"), (30, "warn"),
     (48, "warn"), (49, "ok")],
)
def test_grade(left, expected):
    assert pki.grade(left, warn=48, crit=12) == expected


def test_base_crl_parsed_from_der():
    raw = make_crl(NOW + timedelta(days=6), revoked=3, number=42)
    status = pki.crl_status(BASE, raw, NOW)
    assert status.state == "ok"
    assert status.hours_left == 144.0
    assert status.revoked_count == 3
    assert status.crl_number == 42
    assert status.is_delta is False
    assert status.issuer == "CN=RWG Issuing CA 01"


def test_delta_crl_detected_from_pem():
    raw = make_crl(NOW + timedelta(hours=3), number=43, delta_of=42, pem=True)
    status = pki.crl_status(CrlTarget("delta", "x", 6, 1), raw, NOW)
    assert status.is_delta is True
    assert status.state == "warn"


def test_root_crl_warns_60_days_out():
    # The real deadline: root CRL expires 29 May 2027.
    raw = make_crl(NOW + timedelta(days=50), issuer="RWG Root CA")
    assert pki.crl_status(ROOT, raw, NOW).state == "warn"
    raw = make_crl(NOW + timedelta(days=20), issuer="RWG Root CA")
    assert pki.crl_status(ROOT, raw, NOW).state == "crit"


def test_expired_crl_is_critical():
    raw = make_crl(NOW - timedelta(hours=2))
    assert pki.crl_status(BASE, raw, NOW).state == "crit"


@respx.mock
async def test_check_crl_downloads_and_parses():
    raw = make_crl(NOW + timedelta(days=3))
    respx.get(BASE.url).mock(return_value=httpx.Response(200, content=raw))
    async with httpx.AsyncClient() as client:
        status = await pki.check_crl(client, BASE, now=NOW)
    assert status.state == "ok"


@respx.mock
async def test_check_crl_reports_http_error_on_the_card():
    respx.get(BASE.url).mock(return_value=httpx.Response(404))
    async with httpx.AsyncClient() as client:
        status = await pki.check_crl(client, BASE, now=NOW)
    assert status.state == "error"
    assert "404" in status.error


@respx.mock
async def test_check_crl_reports_garbage():
    respx.get(BASE.url).mock(return_value=httpx.Response(200, content=b"<html>not a crl</html>"))
    async with httpx.AsyncClient() as client:
        status = await pki.check_crl(client, BASE, now=NOW)
    assert status.state == "error"


def test_cert_status_grades_days_left():
    cert, _ = make_cert(NOW + timedelta(days=45))
    der = cert.public_bytes(serialization.Encoding.DER)
    target = CertTarget("fw01", "172.20.10.1", 443, "fw01.lab.rwglover.com", 60, 14)
    status = pki.cert_status(target, der, NOW)
    assert status.state == "warn"
    assert status.days_left == 45.0
    assert status.subject == "CN=fw01.lab.rwglover.com"


@pytest.fixture
def tls_server(tmp_path):
    """A real TLS listener on localhost with a short-lived cert."""
    from datetime import UTC, datetime

    cert, key = make_cert(datetime.now(UTC) + timedelta(days=10), cn="localhost")
    cert_file = tmp_path / "c.pem"
    key_file = tmp_path / "k.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert_file, key_file)

    import socket

    srv = socket.create_server(("127.0.0.1", 0))
    port = srv.getsockname()[1]

    def serve():
        conn, _ = srv.accept()
        try:
            with ctx.wrap_socket(conn, server_side=True) as tls:
                tls.recv(1)
        except (ssl.SSLError, OSError):
            pass

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    yield port
    srv.close()


async def test_check_cert_over_real_tls(tls_server):
    target = CertTarget("local", "127.0.0.1", tls_server, "localhost", 60, 14)
    status = await pki.check_cert(target)
    assert status.state == "crit"
    assert 9 <= status.days_left <= 10


async def test_check_cert_unreachable():
    target = CertTarget("nothing", "127.0.0.1", 9, None, 60, 14)
    status = await pki.check_cert(target, timeout=1)
    assert status.state == "error"
