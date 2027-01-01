import http.client
import ipaddress
import json
import random
import re
import threading
import tomllib
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

import build as preview
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import drill
import reports
import server
import sources
from state import Readings, build, interface_items, item_names, next_run

NET = tomllib.loads((Path(server.HERE) / "network.toml").read_text())
NOW = datetime(2026, 12, 31, 16, 0, tzinfo=UTC)
TS = int(NOW.timestamp())


@pytest.fixture
def good() -> Readings:
    return preview.readings(NET, NOW)


def look(r: Readings, now: datetime = NOW) -> dict:
    return build(NET, r, now)


def test_all_good(good):
    s = look(good)
    assert s["headline"] == {"state": "up", "text": "Good service on all lines"}
    assert s["stations"]["rootca01"]["state"] == "closed"
    assert s["stations"]["gw01"]["state"] == "unwatched"  # never claims an unchecked host is up


def test_nothing_read_yet_is_not_good_service():
    s = look(Readings())
    assert s["headline"]["state"] == "warn"
    assert s["stations"]["dc01"]["state"] == "unknown"


def test_stale_check_is_unknown_not_up(good):
    good.items["DC01", "LDAP Port 389"] = ("1", TS - 3600)
    s = look(good)
    assert s["stations"]["dc01"]["state"] == "unknown"
    assert s["headline"]["text"] == "No reading for DC01"


def test_paused_vm_is_down_although_proxmox_says_running(good):
    good.items["DC01", "LDAP Port 389"] = ("0", TS)
    assert look(good)["stations"]["dc01"]["state"] == "down"


def test_pi_and_zabbix_disagree(good):
    good.probes["ca01"] = False
    s = look(good)["stations"]["ca01"]
    assert (s["state"], s["note"]) == ("warn", "mon01 can reach it, this Pi can't")


def test_offline_root_running_is_flagged(good):
    good.items["pve01", "Node [pve01]: QEMU [ROOTCA01]: Status"] = ("2", TS)
    assert look(good)["headline"]["text"].startswith("ROOTCA01: Running")


def test_pve01_down_without_zabbix(good):
    good.zabbix_error = "timed out"
    good.probes.update(pve01=False, mon01=False, ca01=False)
    s = look(good)
    assert s["headline"]["text"] == "pve01 is down, and every server on it"
    assert s["stations"]["dc01"]["state"] == "down"
    assert s["stations"]["rootca01"]["state"] == "closed"
    assert s["stations"]["fw01"]["state"] == "up"  # from the Pi's own probe
    assert s["lines"]["mgmt"]["in"] is None


def test_problem_lands_on_the_machine_it_names(good):
    good.problems = [
        {"host": "mon01", "text": "DC01 backup failed or had warnings", "severity": 4, "since": TS},
        {"host": "sw01-gs308e", "text": "High ICMP ping loss", "severity": 2, "since": TS},
        {"host": "other", "text": "Something else", "severity": 1, "since": TS},
    ]
    s = look(good)
    assert [p["station"] for p in s["problems"]] == ["dc01", "sw01", None]
    assert s["stations"]["dc01"]["state"] == "warn"
    assert s["headline"]["text"] == "DC01 backup failed or had warnings, and 2 more"


@pytest.mark.parametrize(
    ("value", "age_h", "state"),
    [("RWG-Backup id=1000 job=x", 5, "ok"), ("RWG-Backup id=1001 job=x", 5, "warn"),
     ("RWG-Backup id=1002 job=x", 5, "crit"), ("RWG-Backup id=1000 job=x", 27, "crit"),
     ("garbage", 5, "unknown")],
)  # fmt: skip
def test_backup_status(good, value, age_h, state):
    good.items["mon01", "DC01 backup status"] = (value, TS - age_h * 3600)
    row = next(r for r in look(good)["timetable"] if (r["kind"], r["place"]) == ("backup", "DC01"))
    assert row["state"] == state


def test_expiry_windows(good):
    name = "Root CA revocation list"
    for days, state in ((90, "ok"), (45, "warn"), (20, "crit"), (-1, "crit")):
        good.expiries[name] = NOW + timedelta(days=days)
        s = look(good)
        assert next(r for r in s["timetable"] if r["name"] == name)["state"] == state
    assert s["headline"]["text"] == "CA01, Root CA revocation list: Expired"


def test_unread_timetable_is_not_good_service(good):
    good.expiries = {}
    assert look(good)["headline"]["text"].startswith("No reading for CA01, Root CA")


@pytest.mark.parametrize("vm", [("2", 0), ("0", TS), ("1", TS - 8000)])
def test_old_or_unknown_vm_status_is_not_trusted(good, vm):
    good.items["pve01", "Node [pve01]: QEMU [MGMT01]: Status"] = vm
    assert look(good)["stations"]["mgmt01"]["state"] == "unknown"


def test_next_run():
    assert next_run("03:30", NOW) == datetime(2027, 1, 1, 3, 30, tzinfo=UTC)
    assert next_run("17:00", NOW) == datetime(2026, 12, 31, 17, 0, tzinfo=UTC)


def test_night_dims_unless_something_is_down(good):
    late = NOW.replace(hour=23)
    r = preview.readings(NET, late)
    assert look(r, late)["night"] is True
    assert look(good)["night"] is False
    r.items["DC01", "LDAP Port 389"] = ("0", int(late.timestamp()))
    assert look(r, late)["night"] is False


def test_zabbix_requests_and_answers(monkeypatch):
    asked = []
    rows = {
        "item.get": [
            {"itemid": "1", "name": "ICMP ping", "lastvalue": "1", "lastclock": "9",
             "value_type": "3", "hosts": [{"host": "sw01-gs308e", "name": "sw01"}]},
            {"itemid": "2", "name": "DC01 backup status", "lastvalue": "", "lastclock": "0",
             "value_type": "2", "hosts": [{"host": "mon01", "name": "mon01"}]},
        ],
        "history.get": [{"value": "RWG-Backup id=1000", "clock": "5"}],
        "trigger.get": [{"description": "x", "priority": "4", "lastchange": "7",
                         "hosts": [{"name": "CA01"}]}],
    }  # fmt: skip
    z = sources.Zabbix("https://mon01.example/api_jsonrpc.php", "tok")
    monkeypatch.setattr(z, "call", lambda m, p: asked.append(m) or rows[m])
    items = z.items(item_names(NET))
    assert items["sw01", "ICMP ping"] == items["sw01-gs308e", "ICMP ping"] == ("1", 9)
    assert items["mon01", "DC01 backup status"] == ("RWG-Backup id=1000", 5)
    assert z.problems()[0]["severity"] == 4
    assert all(m.endswith(".get") for m in asked)


def test_token_never_goes_over_http():
    with pytest.raises(ValueError, match="https"):
        sources.Zabbix("http://mon01/api_jsonrpc.php", "tok")


def test_traffic_history_is_kept():
    names = interface_items("re0.20")

    class Fake:
        def items(self, _):
            return {("fw01", names[0]): ("5", TS), ("fw01", names[1]): ("6", TS)}

        def problems(self):
            return []

    lab = server.Lab(NET, Fake())
    lab.poll_zabbix()
    assert lab.r.history["servers"][0][1:] == (5.0, 6.0)
    lab.zabbix = None
    lab.poll_zabbix()
    assert "not set" in lab.r.zabbix_error


@pytest.fixture
def running():
    def start(handler):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        started.append(srv)
        return srv.server_port

    started: list[HTTPServer] = []
    yield start
    for srv in started:
        srv.shutdown()


def test_web_server(running):
    port = running(server.handler(server.Lab(NET, None)))

    def get(path, host=f"127.0.0.1:{server.PORT}"):
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("GET", path, headers={"Host": host})
        resp = c.getresponse()
        return resp.status, resp.read()

    assert get("/")[0] == get("/console.js")[0] == 200
    assert get("/map3d.js")[0] == get("/three/three.core.js")[0] == 200
    assert get("/screens.js")[0] == 200
    assert len(json.loads(get("/api/drill")[1])["choices"]) == 4
    assert json.loads(get("/api/state")[1])["headline"]["state"] == "warn"
    assert get("/api/state", host="evil.example")[0] == 403
    assert get("/../server.py")[0] == get("/network.toml")[0] == 404


def test_probe_and_crl(running):
    key = ec.generate_private_key(ec.SECP256R1())
    due = datetime(2027, 6, 1, tzinfo=UTC)
    crl = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test CA")]))
        .last_update(NOW)
        .next_update(due)
        .sign(key, hashes.SHA256())
    )

    class Crl(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(crl.public_bytes(serialization.Encoding.DER))

        def log_message(self, *args):
            pass

    port = running(Crl)
    assert sources.crl_expiry(f"http://127.0.0.1:{port}/x.crl") == due
    assert sources.probe(f"127.0.0.1:{port}")
    assert not sources.probe("127.0.0.1:1", timeout=0.2)


def straight(per_day: float, days: int, start: float = 50) -> list:
    return [(TS - (days * 24 - h) * 3600, start + per_day * h / 24) for h in range(days * 24)]


def test_disk_forecast():
    assert reports.days_until_full(straight(1, 10), TS) == pytest.approx(40, abs=0.1)
    assert reports.days_until_full(straight(0, 10), TS) == float("inf")
    assert reports.days_until_full(straight(-1, 10), TS) == float("inf")
    assert reports.days_until_full(straight(5, 3), TS) is None  # too early to tell


def test_capacity_states(good):
    def disk():
        return next(m for m in look(good)["capacity"]["meters"] if m["name"] == "VM disks")

    good.meters["VM disks"] = {"now": (60.0, TS), "series": straight(1, 10)}
    assert (disk()["state"], disk()["note"]) == ("warn", "Full in about 40 days")
    good.meters["VM disks"]["now"] = (60.0, TS - 3 * 3600)
    assert (disk()["state"], disk()["now"]) == ("unknown", None)
    del good.meters["VM disks"]
    assert disk()["state"] == "unknown"


NIGHT = datetime(2026, 12, 31, 9, 0, tzinfo=UTC)  # the morning after


def test_night_report():
    at = NIGHT.replace(hour=2).timestamp()
    r = preview.readings(NET, NIGHT)
    assert look(r, NIGHT)["report"]["text"] == "Quiet night"
    event = {"host": "CA01", "text": "x", "severity": 4, "from": at, "to": at + 60}
    earlier = {**event, "from": at - 86400, "to": at - 86000}
    r.events = [event, earlier]  # the second is from the night before
    assert look(r, NIGHT)["report"]["text"] == "1 alert, all cleared"
    r.events = [{**event, "to": None}]
    assert look(r, NIGHT)["report"]["text"] == "1 alert, 1 still open"
    start = NIGHT.replace(hour=0).timestamp() - 2 * 3600
    r.events = [{**event, "from": start - 600, "to": start + 600}]
    assert look(r, NIGHT)["report"]["text"] == "1 alert, all cleared"
    r.events = []
    r.problems = [{"host": "CA01", "text": "x", "severity": 4, "since": start - 600}]
    assert look(r, NIGHT)["report"]["text"] == "1 alert, 1 still open"
    r.problems = []
    r.started = start + 3600
    watched = look(r, NIGHT)["report"]
    assert (watched["state"], "only watched from 23:00" in watched["text"]) == ("unknown", True)
    r.started = NIGHT.timestamp() - 60
    assert "was not watching" in look(r, NIGHT)["report"]["text"]
    r.started = 0
    r.outages = [{"station": "pve01", "from": at, "to": at + 300}]
    assert look(r, NIGHT)["report"]["events"][0]["text"] == "Stopped answering this Pi"


def test_night_never_looks_quiet_without_data():
    r = preview.readings(NET, NIGHT)
    r.events = None
    assert look(r, NIGHT)["report"]["state"] == "unknown"
    r = preview.readings(NET, NIGHT)
    r.items["mon01", "DC01 backup status"] = ("RWG-Backup id=1000", TS - 2 * 86400)
    assert look(r, NIGHT)["report"]["text"] == "Check the DC01 backup"


def test_night_in_progress():
    late = NIGHT.replace(hour=23)
    report = look(preview.readings(NET, late), late)["report"]
    assert report["text"] == "Quiet night so far"
    assert {b["state"] for b in report["backups"]} == {"later"}


def test_security_counts(good):
    def row(name="Failed domain sign-ins"):
        return next(c for c in look(good)["security"] if c["name"] == name)

    hour = TS // 3600 * 3600
    flat = [(hour - h * 3600, 1) for h in range(192, 0, -1)]
    good.counts["Failed domain sign-ins"] = flat
    assert (row()["total"], row()["usual"], row()["state"]) == (24, 24, "ok")
    good.counts["Failed domain sign-ins"] = [*flat[:-1], (hour - 3600, 90)]
    assert row()["state"] == "warn"
    good.counts["Failed domain sign-ins"] = flat[:-10]
    assert (row()["state"], row()["note"]) == ("unknown", "Counting has stopped")
    good.counts["Failed domain sign-ins"] = [*flat[:-9], *flat[-4:]]
    assert (row()["state"], row()["note"]) == ("unknown", "5 hours missing")
    good.counts["Failed domain sign-ins"] = flat[:-1]  # the newest hour is often late
    assert (row()["state"], row()["total"]) == ("ok", 24)
    good.counts["Failed domain sign-ins"] = flat
    del good.log_lines["DC02"]
    assert (row()["state"], row()["note"]) == ("unknown", "No logs from DC02")
    name = "Blocked by the firewall"
    good.counts[name] = [(t, 0 if t >= hour - 86400 else 140) for t, _ in flat]
    assert row(name)["state"] == "warn"
    good.counts = {}
    assert row()["note"] == "Not counted yet"
    good.counts = None
    assert row()["note"] == "No data from Zabbix"


class FakeZabbix:
    """Answers like the Zabbix API, one reply per method."""

    def __init__(self, items):
        self.items_, self.asked = items, []

    def call(self, method, params):
        self.asked.append(method)
        if method == "item.get":
            names = params.get("filter", {}).get("name")
            keys = tuple(params.get("search", {}).get("key_", []))
            return [
                i for i in self.items_
                if (i["name"] in names if names is not None else i["key_"].startswith(keys))
            ]  # fmt: skip
        if method == "trend.get":
            row = {"clock": str(TS - 3600), "num": "60", "value_avg": "0.5"}
            return [{"itemid": i, **row} for i in params["itemids"]]
        if "value" in params:
            base = {"hosts": [{"name": "CA01"}], "severity": "4", "clock": "100"}
            return [
                {**base, "eventid": "1", "name": "a", "r_eventid": "9"},
                {**base, "eventid": "2", "name": "b", "r_eventid": "0"},
            ]
        return [{"eventid": "9", "clock": "160"}]


def test_reports_are_read_from_zabbix(monkeypatch):
    now = int(datetime.now(UTC).timestamp())

    def item(i, name, key, value, host):
        return {"itemid": str(i), "name": name, "key_": key, "lastvalue": value,
                "lastclock": str(now), "hosts": [{"host": host, "name": host}]}  # fmt: skip

    fake = FakeZabbix([
        item(1, "CPU", "proxmox_ve.node.cpu[node/pve01]", "12.5", "pve01"),
        item(2, "FS [/]: Space: Used, in %", "vfs.x", "30", "mon01"),
        item(3, "FS [/]: Space: Used, in %", "vfs.x", "99", "other"),
        item(4, "Node [pve01]: QEMU [DC01]: Memory usage", "proxmox_ve.node.qemu.memory.usage[a]",
             "1024", "pve01"),
        item(5, "DC01 failed sign-ins", "logrt.count[a]", "0", "mon01"),
        item(6, "fw01 blocked connections", "logrt.count[b]", "0", "mon01"),
        item(7, "fw01 log lines", "logrt.count[c]", "0", "mon01"),
    ])  # fmt: skip
    z = sources.Zabbix("https://mon01.example/api_jsonrpc.php", "tok")
    monkeypatch.setattr(z, "call", fake.call)
    lab = server.Lab(NET, z)
    lab.poll_reports()
    assert lab.r.meters["Processor"] == {"now": (12.5, now), "series": [(TS - 3600, 0.5)]}
    assert lab.r.meters["Monitoring disk"]["now"][0] == 30
    assert lab.r.meters["guests"] == [{"name": "DC01", "bytes": 1024}]
    assert lab.r.counts == {"Blocked by the firewall": [(TS - 3600, 30)]}  # no half sums
    assert lab.r.log_lines == {"fw01": [(TS - 3600, 30)]}
    assert [(e["from"], e["to"]) for e in lab.r.events] == [(100, 160), (100, None)]
    assert all(m.endswith(".get") for m in fake.asked)

    def refuse(method, params):
        raise RuntimeError("no permission")

    monkeypatch.setattr(z, "call", refuse)
    lab.poll_reports()
    assert (lab.r.meters, lab.r.counts, lab.r.events) == ({}, None, None)


def test_pi_remembers_outages(monkeypatch):
    lab = server.Lab(NET, None)
    for answer in (True, False, False, True):
        monkeypatch.setattr(sources, "probe", lambda endpoint, a=answer: a)
        lab.poll_probes()
    assert len(lab.r.outages) == sum("probe" in s for s in NET["station"])
    assert all(o["to"] for o in lab.r.outages)


def test_drill_answers():
    rng = random.Random(1)  # noqa: S311
    kinds = set()
    for _ in range(2000):
        q = drill.question(rng)
        kinds.add(q["ask"].split("/")[0][:14])
        assert len(q["choices"]) == len(set(q["choices"])) == 4, q
        right = q["choices"][q["answer"]]
        if "/" in q["ask"]:
            found = re.search(r"(\d+\.\d+\.\d+\.\d+)?/(\d+)", q["ask"])
            net = ipaddress.ip_network(f"{found[1] or '10.0.0.0'}/{found[2]}", strict=False)
            expect = {
                "Which": str(net.network_address),
                "What is the br": str(net.broadcast_address),
                "What is the la": str(net.broadcast_address - 1),
                "What is the su": str(net.netmask),
                "How": f"{net.num_addresses - 2:,}",
            }
            assert right == next(v for k, v in expect.items() if q["ask"].startswith(k)), q
        else:
            need = int(re.search(r"([\d,]+) hosts", q["ask"])[1].replace(",", ""))
            size = 2 ** (32 - int(right[1:])) - 2
            assert size >= need > size // 2 - 1, q
    assert len(kinds) >= 6


def test_rack_fits():
    used = [
        slot for u in NET["rack"]["unit"] for slot in range(u["top"], u["top"] - u["height"], -1)
    ]
    assert sorted(used) == list(range(1, NET["rack"]["slots"] + 1))


def test_map_is_consistent():
    ids = {s["id"] for s in NET["station"]}
    assert {b["station"] for b in NET["backup"]} | {c["station"] for c in NET["cert"]} <= ids
    ends = [p for line in NET["line"] for p in line["points"]]
    assert all(0 < x < 1280 and 96 < y < 636 for x, y in ends)
