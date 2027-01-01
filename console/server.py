"""Rack console: polls the lab and serves one page to the browser on this Pi.

Python standard library plus python3-cryptography, both from apt, so normal
OS updates patch everything. Listens on 127.0.0.1 only.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import tomllib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import drill
import reports
import sources
from state import Readings, build, interface_items, item_names

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
PORT = 8090
HISTORY = 3600  # seconds of traffic kept, in memory only
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2",
}
log = logging.getLogger("console")


class Lab:
    def __init__(self, net: dict, zabbix: sources.Zabbix | None):
        self.net = net
        self.zabbix = zabbix
        self.r = Readings(started=time.time())
        self.lock = threading.Lock()
        self.names = item_names(net)
        self.setup_error = "ZABBIX_URL and ZABBIX_TOKEN are not set"

    def poll_zabbix(self) -> None:
        try:
            if self.zabbix is None:
                raise RuntimeError(self.setup_error)
            items, problems = self.zabbix.items(self.names), self.zabbix.problems()
        except Exception as exc:  # any failure means "no data", never a crash
            with self.lock:
                if self.r.zabbix_error != str(exc):
                    log.warning("Zabbix: %s", exc)
                self.r.zabbix_error = str(exc)
            return
        now = int(time.time())
        with self.lock:
            self.r.items, self.r.problems = items, problems
            self.r.zabbix_error, self.r.zabbix_at = None, now
            for line in self.net["line"]:
                pair = [items.get(("fw01", n)) for n in interface_items(line["interface"])]
                if all(pair):
                    kept = [h for h in self.r.history.get(line["id"], []) if h[0] > now - HISTORY]
                    sample = (now, float(pair[0][0]), float(pair[1][0]))
                    self.r.history[line["id"]] = [*kept, sample]

    def poll_reports(self) -> None:
        """The slow half: a month of hourly averages, and last night's events."""
        if self.zabbix is None:
            return
        now = int(time.time())
        start, _ = reports.night_window(self.net, datetime.now().astimezone())
        meters = self._try("capacity", lambda: self._meters(now))
        counts = self._try("security", lambda: self._counts(now))
        events = self._try("night", lambda: self.zabbix.events(int(start.timestamp()) - 7 * 86400))
        with self.lock:
            self.r.meters, self.r.events = meters or {}, events
            self.r.counts, self.r.log_lines = counts or (None, {})

    @staticmethod
    def _try(what: str, job: Callable):
        """A failed read clears that screen, so old answers never pass for new ones."""
        try:
            return job()
        except Exception as exc:
            log.warning("%s: %s", what, exc)
            return None

    def _meters(self, now: int) -> dict:
        wanted = self.net["capacity"]
        keys = [m["key"] for m in wanted if "key" in m]
        names = [m["item"] for m in wanted if "item" in m]
        guest_keys = ["proxmox_ve.node.qemu.memory.usage[", "proxmox_ve.node.lxc.memory.usage["]
        found = self.zabbix.find(names, keys + guest_keys)
        out: dict = {"guests": []}
        for item in found:
            guest = reports.guest_name(item["name"])
            if guest and item["key_"].startswith(tuple(guest_keys)):
                fresh = now - int(item["lastclock"]) <= 7200
                size = float(item["lastvalue"] or 0) if fresh else None
                out["guests"].append({"name": guest, "bytes": size})
        ids = {}
        for m in wanted:
            for item in found:
                same = item["name"] == m.get("item") or (
                    "key" in m and item["key_"].startswith(m["key"])
                )
                if same and m["place"] in (item["hosts"][0]["host"], item["hosts"][0]["name"]):
                    ids[m["name"]] = item
                    break
        past = self.zabbix.hourly([i["itemid"] for i in ids.values()], now - 30 * 86400)
        for name, item in ids.items():
            out[name] = {
                "now": (float(item["lastvalue"] or 0), int(item["lastclock"])),
                "series": [(t, v) for t, v, _ in past[item["itemid"]]],
            }
        return out

    def _counts(self, now: int) -> tuple[dict, dict]:
        hosts = {h for c in self.net["security"] for h in c["logs"]}
        names = [n for c in self.net["security"] for n in c["items"]]
        found = self.zabbix.find([*names, *(f"{h} log lines" for h in sorted(hosts))], [])
        ids = {item["name"]: item["itemid"] for item in found}
        past = self.zabbix.hourly(list(ids.values()), now - 9 * 86400)
        out = {}
        for c in self.net["security"]:
            if not all(n in ids for n in c["items"]):
                continue  # half a count would read as good news
            parts = [{t: round(avg * num) for t, avg, num in past[ids[n]]} for n in c["items"]]
            both = set.intersection(*(set(p) for p in parts))
            out[c["name"]] = [(t, sum(p[t] for p in parts)) for t in sorted(both)]
        lines = {
            h: [(t, round(avg * num)) for t, avg, num in past[ids[f"{h} log lines"]]]
            for h in hosts
            if f"{h} log lines" in ids
        }
        return out, lines

    def poll_probes(self) -> None:
        targets = {s["id"]: s["probe"] for s in self.net["station"] if "probe" in s}
        with ThreadPoolExecutor(8) as pool:
            result = dict(zip(targets, pool.map(sources.probe, targets.values()), strict=True))
        now = int(time.time())
        with self.lock:
            for station, ok in result.items():
                still = [o for o in self.r.outages if o["station"] == station and o["to"] is None]
                if ok and still:
                    still[0]["to"] = now
                elif not ok and not still:
                    self.r.outages.append({"station": station, "from": now, "to": None})
            self.r.outages = self.r.outages[-200:]
            self.r.probes = result

    def poll_expiries(self) -> None:
        result = {}
        jobs = [(c["name"], lambda c=c: sources.crl_expiry(c["url"])) for c in self.net["crl"]]
        jobs += [
            (c["name"], lambda c=c: sources.cert_expiry(c["endpoint"], c["server_name"]))
            for c in self.net["cert"]
        ]
        for name, job in jobs:
            try:
                result[name] = job()
            except Exception as exc:  # shown as "Couldn't read it"
                log.warning("%s: %s", name, exc)
                result[name] = None
        with self.lock:
            self.r.expiries = result

    def snapshot(self) -> dict:
        with self.lock:
            return build(self.net, self.r, datetime.now().astimezone())


def every(seconds: float, job: Callable[[], None]) -> None:
    def loop() -> None:
        while True:
            try:
                job()
            except Exception:
                log.exception("poll failed")
            time.sleep(seconds)

    threading.Thread(target=loop, daemon=True).start()


def handler(lab: Lab) -> type[BaseHTTPRequestHandler]:
    files = {"/": STATIC / "index.html"}
    files |= {f"/{p.relative_to(STATIC)}": p for p in STATIC.rglob("*") if p.suffix in TYPES}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            # Loopback plus a fixed Host keeps other web pages from reading this one.
            if self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
                return self.reply(403, "text/plain", b"forbidden")
            path = self.path.split("?", 1)[0]
            if path == "/api/map":
                return self.reply(200, "application/json", json.dumps(lab.net).encode())
            if path == "/api/state":
                return self.reply(200, "application/json", json.dumps(lab.snapshot()).encode())
            if path == "/api/drill":
                return self.reply(200, "application/json", json.dumps(drill.question()).encode())
            if path in files:
                file = files[path]
                return self.reply(200, TYPES[file.suffix], file.read_bytes())
            return self.reply(404, "text/plain", b"not found")

        def reply(self, code: int, kind: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass  # one request every few seconds would only wear the SD card

    return Handler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    net = tomllib.loads((HERE / "network.toml").read_text())
    env = os.environ
    lab = Lab(net, None)
    if env.get("ZABBIX_URL") and env.get("ZABBIX_TOKEN"):
        try:
            lab.zabbix = sources.Zabbix(
                env["ZABBIX_URL"], env["ZABBIX_TOKEN"], env.get("ZABBIX_CA_BUNDLE") or None
            )
        except (OSError, ValueError) as exc:  # the Pi's own checks still work without Zabbix
            lab.setup_error = f"Zabbix settings: {exc}"
    every(30, lab.poll_zabbix)
    every(300, lab.poll_reports)
    every(15, lab.poll_probes)
    every(900, lab.poll_expiries)
    log.info("console on http://127.0.0.1:%d", PORT)
    ThreadingHTTPServer(("127.0.0.1", PORT), handler(lab)).serve_forever()


if __name__ == "__main__":
    main()
