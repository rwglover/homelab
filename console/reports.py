"""Capacity, night report and security: what the screens show, from what was read. No network."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

DAY = 86400
Series = list[tuple[int, float]]


def days_until_full(series: Series, now: float) -> float | None:
    """Straight line through the last two weeks. None when there is too little to go on."""
    points = [(t, v) for t, v in series if t > now - 14 * DAY]
    if len(points) < 24 or points[-1][0] - points[0][0] < 4 * DAY:
        return None
    mean_t = sum(t for t, _ in points) / len(points)
    mean_v = sum(v for _, v in points) / len(points)
    spread = sum((t - mean_t) ** 2 for t, _ in points)
    slope = sum((t - mean_t) * (v - mean_v) for t, v in points) / spread
    if slope * DAY < 0.02:  # under 0.02 points a day is flat
        return float("inf")
    return max(0.0, (100 - points[-1][1]) / slope / DAY)


def _outlook(days: float | None) -> str:
    if days is None:
        return "Needs 4 days of data to forecast"
    if days > 730:
        return "Not filling up"
    if days > 365:
        return "Full in more than a year"
    if days < 1:
        return "Full within a day"
    return f"Full in about {round(days)} days"


def capacity(net: dict, readings: dict, now: float) -> dict:
    """readings: {meter name: {"now": (value, clock), "series": [...]}} plus "guests"."""
    meters = []
    for m in net["capacity"]:
        got = readings.get(m["name"], {})
        value, clock = got.get("now", (None, 0))
        fresh = value is not None and now - clock <= 2 * 3600
        series = got.get("series", [])
        row = {"name": m["name"], "place": m["place"], "kind": m["kind"], "state": "ok"}
        row["now"] = value if fresh else None
        row["series"] = [*series, (int(clock), value)] if fresh else series
        days = days_until_full(row["series"], now) if m["kind"] == "disk" else None
        if not fresh:
            row["state"], row["note"] = "unknown", "No reading"
        elif m["kind"] == "disk":
            row["note"] = _outlook(days)
            soon = days if days is not None else float("inf")
            row["state"] = (
                "crit" if value >= 90 or soon < 14 else "warn" if value >= 80 or soon < 60 else "ok"
            )
        else:
            today = [v for t, v in row["series"] if t > now - DAY]
            row["note"] = f"Busiest hour today {max(today):.0f}%"
            row["state"] = "warn" if value >= 90 else "ok"
        meters.append(row)
    guests = sorted(readings.get("guests", []), key=lambda g: -(g["bytes"] or 0))
    return {"meters": meters, "guests": guests}


def guest_name(item_name: str) -> str | None:
    found = re.search(r"(?:QEMU|LXC) \[([^\]]+)\]", item_name)
    return found[1] if found else None


def night_window(net: dict, now: datetime) -> tuple[datetime, datetime]:
    """Tonight if it has started, otherwise the last one."""
    hour, minute = map(int, net["report"]["start"].split(":"))
    start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if start > now:
        start -= timedelta(days=1)
    hour, minute = map(int, net["report"]["end"].split(":"))
    end = start.replace(hour=hour, minute=minute)
    return start, end if end > start else end + timedelta(days=1)


def night(
    net: dict, events: list | None, problems: list, outages: list, board: list,
    now: datetime, started: float,
) -> dict:  # fmt: skip
    """events: Zabbix problems from the past week. problems: what Zabbix has open right now.
    outages: what this Pi saw by itself since it started."""
    start, end = night_window(net, now)
    lo, hi = start.timestamp(), min(end.timestamp(), now.timestamp())
    names = {s["id"]: s["name"] for s in net["station"]}

    def overlaps(e: dict) -> bool:
        return e["from"] <= hi and (e["from"] >= lo or (e["to"] is not None and e["to"] >= lo))

    # Only the list of open problems proves that something from before the night is still open.
    carried = [
        {**p, "from": p["since"], "to": None}
        for p in problems
        if events is not None and p["since"] < lo and p["severity"] >= 2
    ]
    rows = [
        {
            "from": e["from"], "to": e["to"], "place": e["host"], "text": e["text"],
            "state": "crit" if e["severity"] >= 4 else "warn",
        }
        for e in [*(events or []), *carried] if overlaps(e) or e in carried
    ]  # fmt: skip
    rows += [
        {
            "from": o["from"], "to": o["to"], "place": names[o["station"]],
            "text": "Stopped answering this Pi", "state": "crit",
        }
        for o in outages if o["from"] <= hi and (o["to"] is None or o["to"] >= lo)
    ]  # fmt: skip
    backups = []
    for b in net.get("backup", []):
        hour, minute = map(int, b["at"].split(":"))
        due = start.replace(hour=hour, minute=minute)
        due += timedelta(days=1) if due < start else timedelta()
        if due > end:
            continue
        place = names[b["station"]]
        row = next(r for r in board if r["kind"] == "backup" and r["place"] == place)
        last = row["last"]
        if due > now:
            state, note = "later", f"Runs at {b['at']}"
        elif last and last >= due.timestamp() - 600:
            state, note = row["state"], row["note"]
        elif now < due + timedelta(hours=1):
            state, note = "later", "Running, no report yet"
        elif last is None:
            state, note = "unknown", "No report to show"
        else:
            state, note = "crit", "No report from this night"
        backups.append(
            {"place": row["place"], "due": due.timestamp(), "state": state, "note": note}
        )

    still = [r for r in rows if r["to"] is None]
    bad = [b for b in backups if b["state"] in ("warn", "crit")]
    unread = [b for b in backups if b["state"] == "unknown"]
    count = f"{len(rows)} alert{'s' if len(rows) != 1 else ''}"
    so_far = " so far" if now < end else ""
    if still:
        state, text = "crit", f"{count}{so_far}, {len(still)} still open"
    elif bad:
        who = " and ".join(b["place"] for b in bad)
        state, text = "crit", f"Check the {who} backup"
    elif events is None or unread:
        state, text = "unknown", "Can't tell. Zabbix data is missing"
    elif started >= end.timestamp():
        state, text = "unknown", f"{count} in Zabbix, but this Pi was not watching"
    elif started > lo:
        since = datetime.fromtimestamp(started, now.tzinfo).strftime("%H:%M")
        state, text = "unknown", f"{count}, but this Pi only watched from {since}"
    elif rows:
        state, text = "warn", f"{count}{so_far}, all cleared"
    else:
        state, text = "ok", f"Quiet night{so_far}"
    return {
        "from": start.timestamp(), "to": end.timestamp(), "state": state, "text": text,
        "events": sorted(rows, key=lambda r: r["from"]), "backups": backups,
    }  # fmt: skip


def _silent(logs: dict[str, int], lines: dict[str, Series], end: int) -> list[str]:
    """Hosts that sent no log line at all for the hours given."""
    return [
        host
        for host, hours in logs.items()
        if not any(n for t, n in lines.get(host, []) if end - hours * 3600 <= t < end)
    ]


def security(
    net: dict, hours: dict[str, Series] | None, lines: dict[str, Series], now: float
) -> list[dict]:
    """hours: {counter name: [(hour start, count), ...]}. lines: the same per log host.
    A missing counter, hour or log is not zero."""
    out = []
    this_hour = int(now // 3600 * 3600)
    for c in net.get("security", []):
        series = (hours or {}).get(c["name"])
        row = {"name": c["name"], "about": c["about"], "bars": [], "state": "unknown"}
        out.append(row)
        if not series:
            row["note"] = "No data from Zabbix" if hours is None else "Not counted yet"
            continue
        by_hour = dict(series)
        if series[-1][0] < this_hour - 3 * 3600:
            row["note"] = "Counting has stopped"
            continue
        # Zabbix writes an hour's sum when the hour is over, so these are the last 24 full ones.
        # The newest one can arrive a few minutes late.
        end = this_hour if this_hour - 3600 in by_hour else this_hour - 3600
        row["bars"] = [[t, by_hour.get(t)] for t in range(end - DAY, end, 3600)]
        row["total"] = sum(v or 0 for _, v in row["bars"])
        before = [v for t, v in series if end - 8 * DAY <= t < end - DAY]
        if len(before) >= 48:
            row["usual"] = sum(before) / len(before) * 24
            row["note"] = f"A usual day has {row['usual']:,.0f}"
        else:
            row["note"] = "Needs 3 days to know what's usual"
        high = "usual" in row and row["total"] > max(10, 3 * row["usual"])
        none = row["total"] == 0 and row.get("usual", 0) > 24
        missing = sum(v is None for _, v in row["bars"])
        if silent := _silent(c["logs"], lines, end):
            row["note"] = f"No logs from {' or '.join(silent)}"
        elif high or none or (c.get("any") and row["total"]):
            row["state"] = "warn"
        elif missing:
            row["note"] = f"{missing} hour{'s' if missing > 1 else ''} missing"
        else:
            row["state"] = "ok"
    return out
