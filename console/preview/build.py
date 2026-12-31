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
    out["CA01 stops"] = build(net, r, now)

    r = readings(net, now)
    r.items["mon01", "DC01 backup status"] = ("x RWG-Backup id=1002 job=x", ts - 9000)
    failed = "DC01 backup failed or had warnings"
    r.problems = [{"host": "mon01", "text": failed, "severity": 4, "since": ts - 9000}]
    out["Backup fails"] = build(net, r, now)

    r = readings(net, now)
    r.zabbix_error = "timed out"
    r.probes.update(pve01=False, mon01=False, ca01=False)
    out["pve01 dies"] = build(net, r, now)

    out["Night"] = build(asleep, readings(net, now), now)
    return out


def main() -> None:
    net = tomllib.loads((ROOT / "network.toml").read_text())
    data = {"map": net, "scenarios": scenarios(net, datetime.now().astimezone())}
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
    html = html.replace(
        '<script src="/console.js"></script>',
        f"<script>{feed}</script>\n<script>{(static / 'console.js').read_text()}</script>",
    )
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(html)
    shutil.copy(static / "map3d.js", out)
    shutil.copytree(static / "three", out / "three", dirs_exist_ok=True)


if __name__ == "__main__":
    main()
