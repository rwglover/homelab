"""Read-only Proxmox status from the REST API.

Uses an API token for a dedicated user with the PVEAuditor role, so the token
can read status but can't start, stop or change anything.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx
from pydantic import BaseModel

from .pki import State
from .settings import ProxmoxSettings

GIB = 1024**3
STORAGE_WARN_PCT = 80.0
STORAGE_CRIT_PCT = 90.0


class Storage(BaseModel):
    name: str
    type: str
    used_gib: float
    total_gib: float
    used_pct: float
    state: State


class Guest(BaseModel):
    vmid: int
    name: str
    kind: str  # "vm" or "ct"
    running: bool


class Backup(BaseModel):
    finished: datetime | None
    ok: bool | None  # None while a backup is still running
    status: str


class PveStatus(BaseModel):
    node: str
    configured: bool = True
    online: bool = False
    state: State = "error"
    cpu_pct: float = 0.0
    mem_used_gib: float = 0.0
    mem_total_gib: float = 0.0
    uptime_hours: float = 0.0
    storage: list[Storage] = []
    guests: list[Guest] = []
    last_backup: Backup | None = None
    error: str | None = None

    @property
    def guests_running(self) -> int:
        return sum(1 for g in self.guests if g.running)


def not_configured(node: str = "pve01") -> PveStatus:
    return PveStatus(node=node, configured=False, state="warn", error="No API token set")


def _storage(item: dict) -> Storage:
    total = float(item.get("total") or 0)
    used = float(item.get("used") or 0)
    pct = round(used / total * 100, 1) if total else 0.0
    if pct >= STORAGE_CRIT_PCT:
        state: State = "crit"
    elif pct >= STORAGE_WARN_PCT:
        state = "warn"
    else:
        state = "ok"
    return Storage(
        name=item.get("storage", "?"),
        type=item.get("type", "?"),
        used_gib=round(used / GIB, 1),
        total_gib=round(total / GIB, 1),
        used_pct=pct,
        state=state,
    )


def _guests(items: list[dict], kind: str) -> list[Guest]:
    return [
        Guest(
            vmid=int(g.get("vmid", 0)),
            name=g.get("name") or str(g.get("vmid", "?")),
            kind=kind,
            running=g.get("status") == "running",
        )
        for g in items
    ]


def _last_backup(tasks: list[dict]) -> Backup | None:
    if not tasks:
        return None
    task = max(tasks, key=lambda t: t.get("starttime", 0))
    end = task.get("endtime")
    status = task.get("status")
    return Backup(
        finished=datetime.fromtimestamp(end, UTC) if end else None,
        ok=None if status is None else status == "OK",
        status=status or "running",
    )


def _overall(storage: list[Storage], backup: Backup | None) -> State:
    states = [s.state for s in storage]
    if backup is not None and backup.ok is False:
        states.append("crit")
    if "crit" in states:
        return "crit"
    if "warn" in states or backup is None:
        return "warn"
    return "ok"


async def check_proxmox(cfg: ProxmoxSettings, timeout: float = 5.0) -> PveStatus:
    headers = {"Authorization": f"PVEAPIToken={cfg.token_id}={cfg.token_secret}"}
    verify: str | bool = cfg.ca_bundle or True
    base = f"{cfg.base_url}/api2/json/nodes/{cfg.node}"

    async def get(client: httpx.AsyncClient, path: str, **params) -> object:
        resp = await client.get(f"{base}{path}", params=params or None)
        resp.raise_for_status()
        return resp.json()["data"]

    try:
        async with httpx.AsyncClient(headers=headers, verify=verify, timeout=timeout) as client:
            status, storage, qemu, lxc, tasks = await asyncio.gather(
                get(client, "/status"),
                get(client, "/storage"),
                get(client, "/qemu"),
                get(client, "/lxc"),
                get(client, "/tasks", typefilter="vzdump", limit=10),
            )
    except Exception as exc:
        # str(exc) from httpx names the URL and status, never the request headers.
        return PveStatus(node=cfg.node, error=str(exc)[:200] or type(exc).__name__)

    mem = status.get("memory", {})
    stores = [_storage(s) for s in storage if s.get("active", 1) and s.get("enabled", 1)]
    backup = _last_backup(tasks)
    return PveStatus(
        node=cfg.node,
        online=True,
        state=_overall(stores, backup),
        cpu_pct=round(float(status.get("cpu", 0.0)) * 100, 1),
        mem_used_gib=round(mem.get("used", 0) / GIB, 1),
        mem_total_gib=round(mem.get("total", 0) / GIB, 1),
        uptime_hours=round(status.get("uptime", 0) / 3600, 1),
        storage=sorted(stores, key=lambda s: s.name),
        guests=sorted(_guests(qemu, "vm") + _guests(lxc, "ct"), key=lambda g: g.vmid),
        last_backup=backup,
    )
