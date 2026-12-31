import http.client
import json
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


def test_map_is_consistent():
    ids = {s["id"] for s in NET["station"]}
    assert {b["station"] for b in NET["backup"]} | {c["station"] for c in NET["cert"]} <= ids
    ends = [p for line in NET["line"] for p in line["points"]]
    assert all(0 < x < 1280 and 96 < y < 636 for x, y in ends)
