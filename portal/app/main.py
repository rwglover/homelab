"""Lab ops portal: one page with PKI, certificate and Proxmox status.

Login is handled in front of the app (Caddy basic auth now, Keycloak later).
The app listens on 127.0.0.1 only, so nothing can reach it without going
through Caddy. It never makes access decisions from request headers.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import pki, proxmox
from .cache import TtlCache
from .settings import Settings, load_settings

HERE = Path(__file__).resolve().parent
PKI_TTL_SECONDS = 300.0
PVE_TTL_SECONDS = 30.0

RANK = {"ok": 0, "warn": 1, "error": 2, "crit": 3}


def worst(states: list[str]) -> str:
    return max(states, key=lambda s: RANK[s]) if states else "ok"


def tiles(
    crls: list[pki.CrlStatus], certs: list[pki.CertStatus], pve: proxmox.PveStatus
) -> list[dict]:
    """The four numbers across the top of the page: value, label, state."""
    out: list[dict] = []

    root = next((c for c in crls if "root" in c.name.lower()), crls[0] if crls else None)
    if root is not None:
        days = None if root.hours_left is None else round(root.hours_left / 24)
        out.append({"value": "n/a" if days is None else days, "label": "Days to root CRL expiry",
                    "state": root.state})

    live = [c for c in certs if c.days_left is not None]
    if live:
        soonest = min(live, key=lambda c: c.days_left)
        out.append({"value": round(soonest.days_left), "label": "Days to next cert expiry",
                    "state": soonest.state})
    elif certs:
        out.append({"value": "n/a", "label": "Days to next cert expiry", "state": "error"})

    if pve.online:
        out.append({"value": f"{pve.guests_running}/{len(pve.guests)}", "label": "Guests running",
                    "state": "ok"})
        fullest = max(pve.storage, key=lambda s: s.used_pct, default=None)
        if fullest is not None:
            out.append({"value": f"{fullest.used_pct:.0f}%", "label": f"{fullest.name} used",
                        "state": fullest.state})
    else:
        out.append({"value": "n/a", "label": "Proxmox", "state": pve.state})
    return out


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    app = FastAPI(title="RWG lab ops portal", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")

    pki_cache: TtlCache[tuple[list[pki.CrlStatus], list[pki.CertStatus]]] = TtlCache(
        PKI_TTL_SECONDS
    )
    pve_cache: TtlCache[proxmox.PveStatus] = TtlCache(PVE_TTL_SECONDS)

    async def load_pve() -> proxmox.PveStatus:
        if settings.proxmox is None:
            return proxmox.not_configured()
        return await proxmox.check_proxmox(settings.proxmox)

    async def snapshot() -> dict:
        crls, certs = await pki_cache.get(lambda: pki.check_all(settings.crls, settings.certs))
        pve = await pve_cache.get(load_pve)
        return {
            "checked_at": datetime.now(UTC),
            "overall": worst([c.state for c in crls] + [c.state for c in certs] + [pve.state]),
            "tiles": tiles(crls, certs, pve),
            "crls": crls,
            "certs": certs,
            "pve": pve,
        }

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        # Browsers ask for /favicon.ico on their own; a PNG works there.
        return FileResponse(HERE / "static" / "favicon-32.png", media_type="image/png")

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        context = await snapshot()
        context["user"] = request.headers.get("X-Portal-User", "")
        return templates.TemplateResponse(request, "index.html", context)

    @app.get("/partials/status", response_class=HTMLResponse)
    async def partial_status(request: Request):
        return templates.TemplateResponse(request, "partials/status.html", await snapshot())

    @app.get("/api/status")
    async def api_status() -> dict:
        data = await snapshot()
        return {
            "checked_at": data["checked_at"].isoformat(),
            "overall": data["overall"],
            "crls": [c.model_dump(mode="json") for c in data["crls"]],
            "certs": [c.model_dump(mode="json") for c in data["certs"]],
            "proxmox": data["pve"].model_dump(mode="json"),
        }

    return app


app = create_app()
