"""Build a preview of the console with made-up readings, as a folder.

Run:  python3 console/preview/build.py out/   then serve it, for example
      python3 -m http.server -d out 8099
The scenarios go through the real state.py, so the preview shows what the Pi would show.
"""

from __future__ import annotations

import base64
import json
import math
import random
import re
import shutil
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import drill  # noqa: E402
from state import STORAGE, Readings, build, interface_items, vm_item  # noqa: E402

RATES = {  # typical bits per second: towards fw01, away from it
    "internet": (4.2e6, 6.1e5), "remote": (0, 0), "mgmt": (9.4e5, 3.8e6), "servers": (2.6e5, 1.9e5),
    "clients": (0, 0), "dmz": (3.1e4, 5.2e4), "cloud": (4.4e4, 8.7e4),
}  # fmt: skip


def readings(net: dict, now: datetime) -> Readings:
    ts, rng = int(now.timestamp()), random.Random(7)  # noqa: S311
    r = Readings(zabbix_error=None, zabbix_at=ts)
    for s in net["station"]:
        if "check" in s:
            r.items[tuple(s["check"])] = ("1", ts - 20)
        if "vm" in s:
            r.items["pve01", vm_item(s)] = ("1" if s["id"] == "rootca01" else "2", ts - 60)
        if "probe" in s:
            r.probes[s["id"]] = True
    for n, line in enumerate(net["line"]):
        pair = RATES[line["id"]]
        for name, value in zip(interface_items(line["interface"]), pair, strict=True):
            r.items["fw01", name] = (str(value), ts - 20)
        wave = [
            [v * (0.75 + 0.35 * math.sin(i / 9 + n + k) + rng.random() * 0.4) for i in range(120)]
            for k, v in enumerate(pair)
        ]
        samples = enumerate(zip(*wave, strict=True))
        r.history[line["id"]] = [(ts - 3570 + i * 30, *pair) for i, pair in samples]
    for store, pct in zip(STORAGE.values(), ("34", "22"), strict=True):
        r.items["pve01", store] = (pct, ts - 300)
    for b in net["backup"]:
        hour, minute = map(int, b["at"].split(":"))
        last = now.replace(hour=hour, minute=minute, second=40)
        last -= timedelta(days=1) if last > now else timedelta()
        r.items["mon01", b["item"]] = ("x x RWG-Backup id=1000 job=x", int(last.timestamp()))
    memory = {"mon01": 2.1, "MGMT01": 1.9, "DC01": 1.8, "CA01": 1.6, "change-dev01": 1.2}
    r.meters = {"guests": [{"name": n, "bytes": g * 2**30} for n, g in memory.items()]}
    shapes = {"Processor": (9, 0, 7), "Memory": (41, 0, 2), "VM disks": (17, 0.55, 0.3),
              "ISOs and backups": (34, 0.02, 0.1), "Monitoring disk": (22, 1.05, 0.4)}  # fmt: skip
    hour = ts // 3600 * 3600
    for m in net["capacity"]:
        base, per_day, wobble = shapes[m["name"]]
        hours = range(9 * 24, 0, -1)  # mon01 has been collecting since 22 December
        series = [
            (
                hour - h * 3600,
                base + per_day * (9 - h / 24) + wobble * (math.sin(h / 4) + rng.random()),
            )
            for h in hours
        ]
        r.meters[m["name"]] = {"now": (series[-1][1], ts - 60), "series": series}
    r.counts = {}
    for c, rate in zip(net["security"], (140, 0.15, 0, 0), strict=True):
        r.counts[c["name"]] = [
            (
                hour - h * 3600,
                round(rate * (0.6 + 0.8 * rng.random())) if rate > 1 else int(rng.random() < rate),
            )
            for h in range(8 * 24, 0, -1)
        ]
    lines = [(hour - h * 3600, 900) for h in range(24, 0, -1)]
    r.log_lines = dict.fromkeys(("fw01", "DC01", "DC02"), lines)
    r.events = []
    r.expiries = {
        "Root CA revocation list": datetime.fromisoformat("2027-06-01T15:12:00+00:00"),
        "Issuing CA revocation list, weekly": now + timedelta(days=5, hours=3),
        "Issuing CA revocation list, daily": now + timedelta(hours=19),
        "fw01 web certificate": now + timedelta(days=712),
        "pve01 web certificate": now + timedelta(days=713),
        "mon01 web certificate": now + timedelta(days=720),
    }
    return r


def scenarios(net: dict, now: datetime) -> dict[str, dict]:
    ts = int(now.timestamp())
    asleep = {**net, "night": {"start": "00:00", "end": "23:59"}}
    net = {k: v for k, v in net.items() if k != "night"}  # so the others show at any hour
    out = {"Normal day": build(net, readings(net, now), now)}

    r = readings(net, now)
    r.items["CA01", "HTTP Port 80"] = ("0", ts - 20)
    r.probes["ca01"] = False
    r.problems = [{"host": "CA01", "text": "CA01 HTTP 80 down", "severity": 4, "since": ts - 140}]
    r.events = [
        {"host": "CA01", "text": "CA01 HTTP 80 down", "severity": 4, "from": ts - 140, "to": None}
    ]
    out["CA01 stops"] = build(net, r, now)

    r = readings(net, now)
    failed_at = r.items["mon01", "DC01 backup status"][1]
    r.items["mon01", "DC01 backup status"] = ("x RWG-Backup id=1002 job=x", failed_at)
    failed = "DC01 backup failed or had warnings"
    r.problems = [{"host": "mon01", "text": failed, "severity": 4, "since": failed_at}]
    r.events = [{"host": "DC01", "text": failed, "severity": 4, "from": failed_at, "to": None}]
    out["Backup fails"] = build(net, r, now)

    r = readings(net, now)
    r.zabbix_error = "timed out"
    r.probes.update(pve01=False, mon01=False, ca01=False)
    r.outages = [{"station": s, "from": ts - 200, "to": None} for s in ("pve01", "mon01", "ca01")]
    out["pve01 dies"] = build(net, r, now)

    r = readings(net, now)
    r.events = [
        {"host": h, "text": t, "severity": s, "from": failed_at + a * 60, "to": failed_at + b * 60}
        for h, t, s, a, b in (
            ("fw01", "WAN packet loss is high", 3, -260, -215),
            ("DC01", "DC01 LDAP 389 down", 4, -95, -81),
            ("CA01", "CA01 HTTP 80 down", 4, -94, -79),
        )
    ]
    hour = ts // 3600 * 3600
    lockouts = r.counts["Account lockouts"]
    r.counts["Account lockouts"] = [(t, 2 if t == hour - 7200 else n) for t, n in lockouts]
    signins = r.counts["Failed domain sign-ins"]
    r.counts["Failed domain sign-ins"] = [(t, 31 if t == hour - 7200 else n) for t, n in signins]
    out["Rough night"] = build(net, r, now)

    out["Dimmed"] = build(asleep, readings(net, now), now)
    return out


def main() -> None:
    net = tomllib.loads((ROOT / "network.toml").read_text())
    rng = random.Random(3)  # noqa: S311
    data = {
        "drill": [drill.question(rng) for _ in range(60)],
        "map": net,
        "scenarios": scenarios(net, datetime.now().astimezone()),
    }
    static = ROOT / "static"

    def font(match: re.Match) -> str:
        raw = base64.b64encode((static / match[1]).read_bytes()).decode()
        return f'url("data:font/woff2;base64,{raw}")'

    css = re.sub(r'url\("(fonts/[^"]+)"\)', font, (static / "console.css").read_text())
    here = Path(__file__).parent
    html = (static / "index.html").read_text()
    html = html.replace(
        '<link rel="stylesheet" href="/console.css">',
        f"<style>{css}\n{(here / 'preview.css').read_text()}</style>",
    )
    html = html.replace("width=1280", "width=device-width, initial-scale=1").replace(
        "<title>Lab metro</title>",
        "<title>Rack console preview</title>\n"
        '<meta name="claude:search" content="Preview of a home lab status screen for a 9 inch '
        "rack touchscreen. The network is drawn as a dark metro map with coloured lines, stations "
        'and moving trains, plus a timetable and a problem list. Sample data only.">',
    )
    feed = f"const DATA = {json.dumps(data).replace('<', chr(92) + 'u003c')};\n"
    feed += (here / "preview.js").read_text()
    html = html.replace('<script src="/screens.js"></script>\n', "")
    html = html.replace(
        '<script src="/console.js"></script>',
        f"<script>{feed}</script>\n<script>{(static / 'screens.js').read_text()}</script>\n"
        f"<script>{(static / 'console.js').read_text()}</script>",
    )
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(html)
    shutil.copy(static / "map3d.js", out)
    shutil.copytree(static / "three", out / "three", dirs_exist_ok=True)


if __name__ == "__main__":
    main()
