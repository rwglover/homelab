"""Portal settings: secrets from the environment, check targets from targets.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_TARGETS = Path(__file__).resolve().parent.parent / "targets.toml"


@dataclass(frozen=True)
class CrlTarget:
    name: str
    url: str
    warn_hours: float
    crit_hours: float


@dataclass(frozen=True)
class CertTarget:
    name: str
    host: str
    port: int
    server_name: str | None
    warn_days: float
    crit_days: float


@dataclass(frozen=True)
class ProxmoxSettings:
    base_url: str
    node: str
    token_id: str
    token_secret: str
    ca_bundle: str | None


@dataclass(frozen=True)
class Settings:
    crls: list[CrlTarget] = field(default_factory=list)
    certs: list[CertTarget] = field(default_factory=list)
    proxmox: ProxmoxSettings | None = None


def load_targets(path: Path) -> tuple[list[CrlTarget], list[CertTarget]]:
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    crls = [
        CrlTarget(
            name=c["name"],
            url=c["url"],
            warn_hours=float(c["warn_hours"]),
            crit_hours=float(c["crit_hours"]),
        )
        for c in data.get("crl", [])
    ]
    certs = [
        CertTarget(
            name=c["name"],
            host=c["host"],
            port=int(c["port"]),
            server_name=c.get("server_name"),
            warn_days=float(c["warn_days"]),
            crit_days=float(c["crit_days"]),
        )
        for c in data.get("cert", [])
    ]
    return crls, certs


def load_proxmox(env: dict[str, str]) -> ProxmoxSettings | None:
    """Proxmox is optional: without a token the card shows "not configured"."""
    token_id = env.get("PVE_TOKEN_ID", "")
    token_secret = env.get("PVE_TOKEN_SECRET", "")
    if not token_id or not token_secret:
        return None
    return ProxmoxSettings(
        base_url=env.get("PVE_BASE_URL", "https://pve01.lab.rwglover.com:8006").rstrip("/"),
        node=env.get("PVE_NODE", "pve01"),
        token_id=token_id,
        token_secret=token_secret,
        ca_bundle=env.get("PVE_CA_BUNDLE") or None,
    )


def load_settings(env: dict[str, str] | None = None) -> Settings:
    env = dict(os.environ) if env is None else env
    targets_path = Path(env.get("PORTAL_TARGETS", str(DEFAULT_TARGETS)))
    crls, certs = load_targets(targets_path)
    return Settings(crls=crls, certs=certs, proxmox=load_proxmox(env))
