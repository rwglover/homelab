"""Turn raw readings into what the screen shows. No network access here, so it is easy to test."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import reports

STALE = 600  # a check older than this no longer proves anything
VM_STALE = 7200  # Zabbix only repeats an unchanged guest status about once an hour
HIGH = 4  # Zabbix severity: 4 High, 5 Disaster


@dataclass
class Readings:
    """The newest answers from every source. None means "never asked" or "no answer"."""

    items: dict[tuple[str, str], tuple[str, int]] = field(default_factory=dict)
    problems: list[dict] = field(default_factory=list)
    zabbix_error: str | None = "not asked yet"
    zabbix_at: float = 0
    probes: dict[str, bool] = field(default_factory=dict)
    expiries: dict[str, datetime | None] = field(default_factory=dict)
    meters: dict = field(default_factory=dict)
    counts: dict | None = None
    log_lines: dict = field(default_factory=dict)  # {host: [(hour, lines), ...]}
    events: list[dict] | None = None
    outages: list[dict] = field(default_factory=list)
    started: float = 0  # when this Pi began watching
    history: dict[str, list[tuple[int, float, float]]] = field(default_factory=dict)


def interface_items(name: str) -> tuple[str, str]:
    return f"Interface [{name}()]: Bits received", f"Interface [{name}()]: Bits sent"


STORAGE = {
    "local": "Node [pve01]: Storage [local]: Utilization",
    "local-lvm": "Node [pve01]: Storage [local-lvm]: Utilization",
}


def item_names(net: dict) -> set[str]:
    names = set(STORAGE.values())
    for line in net["line"]:
        names.update(interface_items(line["interface"]))
    for s in net["station"]:
        if "check" in s:
            names.add(s["check"][1])
        if "vm" in s:
            names.add(vm_item(s))
    names.update(b["item"] for b in net.get("backup", []))
    return names


def vm_item(station: dict) -> str:
    return f"Node [pve01]: {station['vm']}: Status"


def _station(s: dict, r: Readings, now: float) -> dict:
    zabbix = r.zabbix_error is None
    checks, votes, state, note = [], [], None, ""

    if "check" in s:
        value = r.items.get(tuple(s["check"])) if zabbix else None
        ok = None
        if value and now - value[1] <= STALE:
            ok = float(value[0]) == 1
        checks.append({"name": s["check"][1], "by": "mon01", "ok": ok})
        votes.append(ok)
    if "probe" in s:
        ok = r.probes.get(s["id"])
        checks.append({"name": f"Port {s['probe'].rsplit(':', 1)[1]}", "by": "this Pi", "ok": ok})
        votes.append(ok)

    vm = r.items.get(("pve01", vm_item(s))) if "vm" in s and zabbix else None
    # 1 is stopped and 2 is running. Zabbix gives 0 for "unknown" and for "nothing recent".
    if vm and (vm[0] not in ("1", "2") or now - vm[1] > VM_STALE):
        vm = None
    if vm:
        running = vm[0] == "2"
        # Proxmox calls a paused guest "running", so this never outvotes a real check.
        checks.append({"name": "Proxmox says running", "by": "mon01", "ok": running})
        if not running and s.get("stopped") == "closed":
            state, note = "closed", "Powered off, as planned"
        elif running and s.get("running") == "warn":
            state, note = "warn", "Running. Power it off when you're done."
        elif not votes:
            votes.append(running)

    if state is None:
        known = [v for v in votes if v is not None]
        if not votes and "vm" not in s:
            state, note = "unwatched", "No check yet"
        elif not known:
            state, note = "unknown", "No reading"
        elif all(known):
            state, note = "up", "Answering"
        elif not any(known):
            state, note = "down", "Not answering"
        else:
            seen_by_pi = r.probes.get(s["id"])
            state = "warn"
            note = "This Pi can reach it, mon01 can't" if seen_by_pi else (
                "mon01 can reach it, this Pi can't"
            )
    return {"state": state, "note": note, "checks": checks, "facts": []}


def _problem_station(p: dict, net: dict) -> str | None:
    """Backup triggers live on mon01 but name the machine they are about, so look there first."""
    first = p["text"].split(" ", 1)[0].lower()
    by_name = {s["name"].lower(): s["id"] for s in net["station"]}
    host = p["host"].lower()
    return by_name.get(first) or by_name.get(host) or by_name.get(host.split("-", 1)[0])


def _due(
    kind: str, name: str, place: str, due: datetime | None, state: str, note: str, last=None
) -> dict:
    return {
        "kind": kind,
        "name": name,
        "place": place,
        "due": due.timestamp() if due else None,
        "state": state,
        "note": note,
        "last": last,
    }


def next_run(at: str, now: datetime) -> datetime:
    hour, minute = map(int, at.split(":"))
    run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return run if run > now else run + timedelta(days=1)


def _timetable(net: dict, r: Readings, now: datetime) -> list[dict]:
    rows = []
    names = {s["id"]: s["name"] for s in net["station"]}
    for b in net.get("backup", []):
        last = r.items.get(("mon01", b["item"])) if r.zabbix_error is None else None
        state, note = "unknown", "No report to show"
        if last and last[1]:
            code = re.search(r"\bid=(100[0-2])\b", last[0])
            when = datetime.fromtimestamp(last[1], now.tzinfo)
            stamp = f"{when:%a %H:%M}"
            if now - when > timedelta(hours=b["late_hours"]):
                state, note = "crit", f"Late. Last report {stamp}"
            elif not code:
                state, note = "unknown", "Report not understood"
            elif code[1] == "1000":
                state, note = "ok", f"Last run good, {stamp}"
            elif code[1] == "1001":
                state, note = "warn", f"Last run had warnings, {stamp}"
            else:
                state, note = "crit", f"Last run failed, {stamp}"
        due = next_run(b["at"], now)
        seen = last[1] if last and last[1] else None
        rows.append(_due("backup", "Backup", names[b["station"]], due, state, note, seen))
    for kind, place in (("crl", "CA01"), ("cert", "")):
        for c in net.get(kind, []):
            where = place or names[c["station"]]
            expiry = r.expiries.get(c["name"])
            if expiry is None:
                rows.append(_due(kind, c["name"], where, None, "unknown", "Couldn't read it"))
                continue
            left = (expiry - now).total_seconds() / 3600
            state, note = "ok", "In date"
            if left <= 0:
                state, note = "crit", "Expired"
            elif left <= c["crit_hours"]:
                state, note = "crit", "Renew now"
            elif left <= c["warn_hours"]:
                state, note = "warn", "Renew soon"
            rows.append(_due(kind, c["name"], where, expiry, state, note))
    rows.sort(key=lambda row: (row["due"] is None, row["due"] or 0))
    return rows


def _names(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _headline(net: dict, stations: dict, problems: list, board: list, r: Readings) -> dict:
    name = {s["id"]: s["name"] for s in net["station"]}
    down = [i for i, s in stations.items() if s["state"] == "down"]
    if "fw01" in down:
        return {"state": "down", "text": "fw01 is down, so every line is closed"}
    if "pve01" in down:
        return {"state": "down", "text": "pve01 is down, and every server on it"}
    if down == ["world"]:
        return {"state": "down", "text": "No internet. The lab itself is running"}
    if down:
        if len(down) > 3:
            return {"state": "down", "text": f"{len(down)} stations are not answering"}
        verb = "is" if len(down) == 1 else "are"
        return {"state": "down", "text": f"{_names([name[i] for i in down])} {verb} not answering"}
    if r.zabbix_error is not None:
        return {"state": "warn", "text": "No data from Zabbix. Showing this Pi's own checks"}
    if problems:
        more = f", and {len(problems) - 1} more" if len(problems) > 1 else ""
        return {"state": "warn", "text": problems[0]["text"] + more}
    odd = [i for i, s in stations.items() if s["state"] == "warn"]
    if odd:
        return {"state": "warn", "text": f"{name[odd[0]]}: {stations[odd[0]]['note']}"}
    late = [row for row in board if row["state"] in ("warn", "crit")]
    if late:
        row = late[0]
        return {"state": "warn", "text": f"{row['place']}, {row['name']}: {row['note']}"}
    blind = [name[i] for i, s in stations.items() if s["state"] == "unknown"]
    if blind:
        return {"state": "warn", "text": f"No reading for {_names(blind[:3])}"}
    unread = [row for row in board if row["state"] == "unknown"]
    if unread:
        row, more = unread[0], f", and {len(unread) - 1} more" if len(unread) > 1 else ""
        return {"state": "warn", "text": f"No reading for {row['place']}, {row['name']}{more}"}
    return {"state": "up", "text": "Good service on all lines"}


def _in_night(net: dict, now: datetime) -> bool:
    night = net.get("night")
    if not night:
        return False
    clock = f"{now:%H:%M}"
    start, end = night["start"], night["end"]
    return start <= clock < end if start <= end else clock >= start or clock < end


def _night(net: dict, r: Readings, live: bool, board: list, now: datetime) -> dict:
    events = r.events if live else None
    return reports.night(net, events, r.problems, r.outages, board, now, r.started)


def build(net: dict, r: Readings, now: datetime) -> dict:
    ts = now.timestamp()
    stations = {s["id"]: _station(s, r, ts) for s in net["station"]}
    live = r.zabbix_error is None

    # With pve01 gone, its guests are gone too, even where nothing else can check them.
    if stations["pve01"]["state"] == "down":
        for s in net["station"]:
            if s.get("on_pve") and stations[s["id"]]["state"] == "unknown":
                off = s.get("running") == "warn"  # the offline root was off already
                stations[s["id"]].update(
                    state="closed" if off else "down",
                    note="Powered off, as planned" if off else "Down with pve01",
                )

    problems = []
    for p in sorted(r.problems if live else [], key=lambda p: (-p["severity"], -p["since"])):
        where = _problem_station(p, net)
        problems.append({**p, "station": where})
        if where and stations[where]["state"] in ("up", "unwatched") and p["severity"] >= 2:
            stations[where].update(state="warn", note=p["text"])

    board = _timetable(net, r, now)
    if live:
        for label, item in STORAGE.items():
            value = r.items.get(("pve01", item))
            if value and ts - value[1] <= VM_STALE:
                stations["pve01"]["facts"].append([f"{label} used", f"{float(value[0]):.0f}%"])
    for b, row in ((b, row) for b in net.get("backup", []) for row in board):
        if row["kind"] == "backup" and row["place"].lower() == b["station"]:
            stations[b["station"]]["facts"].append(["Backup", row["note"]])

    lines = {}
    for line in net["line"]:
        values = [r.items.get(("fw01", n)) for n in interface_items(line["interface"])]
        fresh = live and all(v and ts - v[1] <= STALE for v in values)
        lines[line["id"]] = {
            "in": float(values[0][0]) if fresh else None,
            "out": float(values[1][0]) if fresh else None,
            "history": r.history.get(line["id"], []),
        }

    headline = _headline(net, stations, problems, board, r)
    return {
        "now": ts,
        "headline": headline,
        "stations": stations,
        "lines": lines,
        "problems": problems,
        "timetable": board,
        "capacity": reports.capacity(net, r.meters, ts),
        "report": _night(net, r, live, board, now),
        "security": reports.security(net, r.counts if live else None, r.log_lines, ts),
        "zabbix": {"ok": live, "at": r.zabbix_at or None},
        "night": _in_night(net, now)
        and headline["state"] != "down"
        and not any(p["severity"] >= HIGH for p in problems),
    }
