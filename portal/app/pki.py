"""PKI checks: CRL freshness and TLS certificate expiry.

Both checks are read-only. CRLs are downloaded over plain HTTP, the way every
client in the lab gets them. Certificates are read from a TLS handshake; the
portal sends no data and no credentials to those hosts.
"""

from __future__ import annotations

import asyncio
import socket
import ssl
from datetime import UTC, datetime
from typing import Literal

import httpx
from cryptography import x509
from cryptography.x509.oid import ExtensionOID
from pydantic import BaseModel

from .settings import CertTarget, CrlTarget

State = Literal["ok", "warn", "crit", "error"]


class CrlStatus(BaseModel):
    name: str
    url: str
    state: State
    issuer: str | None = None
    is_delta: bool = False
    crl_number: int | None = None
    last_update: datetime | None = None
    next_update: datetime | None = None
    hours_left: float | None = None
    revoked_count: int = 0
    error: str | None = None


class CertStatus(BaseModel):
    name: str
    endpoint: str
    state: State
    subject: str | None = None
    issuer: str | None = None
    not_after: datetime | None = None
    days_left: float | None = None
    error: str | None = None


def grade(left: float | None, warn: float, crit: float) -> State:
    """Map time left to a state. At or below zero is always critical."""
    if left is None:
        return "error"
    if left <= 0 or left <= crit:
        return "crit"
    if left <= warn:
        return "warn"
    return "ok"


def parse_crl(raw: bytes) -> x509.CertificateRevocationList:
    if b"-----BEGIN X509 CRL-----" in raw:
        return x509.load_pem_x509_crl(raw)
    return x509.load_der_x509_crl(raw)


def _extension_value(crl: x509.CertificateRevocationList, oid: x509.ObjectIdentifier):
    try:
        return crl.extensions.get_extension_for_oid(oid).value
    except x509.ExtensionNotFound:
        return None


def crl_status(target: CrlTarget, raw: bytes, now: datetime) -> CrlStatus:
    crl = parse_crl(raw)
    next_update = crl.next_update_utc
    hours_left = None
    if next_update is not None:
        hours_left = round((next_update - now).total_seconds() / 3600, 1)
    number = _extension_value(crl, ExtensionOID.CRL_NUMBER)
    delta = _extension_value(crl, ExtensionOID.DELTA_CRL_INDICATOR)
    return CrlStatus(
        name=target.name,
        url=target.url,
        state=grade(hours_left, target.warn_hours, target.crit_hours),
        issuer=crl.issuer.rfc4514_string(),
        is_delta=delta is not None,
        crl_number=number.crl_number if number is not None else None,
        last_update=crl.last_update_utc,
        next_update=next_update,
        hours_left=hours_left,
        revoked_count=len(crl),
    )


async def check_crl(
    client: httpx.AsyncClient, target: CrlTarget, now: datetime | None = None
) -> CrlStatus:
    now = now or datetime.now(UTC)
    try:
        resp = await client.get(target.url)
        resp.raise_for_status()
        return crl_status(target, resp.content, now)
    except Exception as exc:  # report any failure on the card instead of crashing the page
        return CrlStatus(name=target.name, url=target.url, state="error", error=_short(exc))


def fetch_peer_cert(host: str, port: int, server_name: str | None, timeout: float) -> bytes:
    """Return the server's leaf certificate (DER) from a TLS handshake.

    Verification is off on purpose: the point is to see the expiry date even
    when a certificate is already expired or its chain is broken.
    """
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=server_name or host) as tls:
            der = tls.getpeercert(binary_form=True)
    if not der:
        raise ValueError("server sent no certificate")
    return der


def cert_status(target: CertTarget, der: bytes, now: datetime) -> CertStatus:
    cert = x509.load_der_x509_certificate(der)
    days_left = round((cert.not_valid_after_utc - now).total_seconds() / 86400, 1)
    return CertStatus(
        name=target.name,
        endpoint=f"{target.host}:{target.port}",
        state=grade(days_left, target.warn_days, target.crit_days),
        subject=cert.subject.rfc4514_string(),
        issuer=cert.issuer.rfc4514_string(),
        not_after=cert.not_valid_after_utc,
        days_left=days_left,
    )


async def check_cert(
    target: CertTarget, now: datetime | None = None, timeout: float = 5.0
) -> CertStatus:
    now = now or datetime.now(UTC)
    try:
        der = await asyncio.to_thread(
            fetch_peer_cert, target.host, target.port, target.server_name, timeout
        )
        return cert_status(target, der, now)
    except Exception as exc:
        return CertStatus(
            name=target.name,
            endpoint=f"{target.host}:{target.port}",
            state="error",
            error=_short(exc),
        )


async def check_all(
    crls: list[CrlTarget], certs: list[CertTarget], timeout: float = 5.0
) -> tuple[list[CrlStatus], list[CertStatus]]:
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        crl_results = await asyncio.gather(*(check_crl(client, t) for t in crls))
    cert_results = await asyncio.gather(*(check_cert(t, timeout=timeout) for t in certs))
    return list(crl_results), list(cert_results)


def _short(exc: Exception) -> str:
    text = str(exc) or type(exc).__name__
    return text if len(text) <= 200 else text[:197] + "..."
