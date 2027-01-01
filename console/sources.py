"""Everything the console reads. All of it is read-only.

Zabbix API (get methods only), TCP connects from the Pi itself, CRL downloads
over HTTP, and certificate expiry from a TLS handshake.
"""

from __future__ import annotations

import json
import socket
import ssl
import urllib.request
from collections.abc import Iterable
from datetime import datetime

from cryptography import x509

TIMEOUT = 6
LOG = "2"  # Zabbix value type of a log item
MAX_BYTES = 8 * 1024 * 1024


class Zabbix:
    def __init__(self, url: str, token: str, ca_bundle: str | None = None):
        if not url.startswith("https://"):
            raise ValueError("ZABBIX_URL must start with https://, or the token travels in clear")
        self.url = url
        self._token = token
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=ca_bundle)),
            _NoRedirect(),  # a redirect would carry the token to another address
        )

    def call(self, method: str, params: dict) -> list:
        body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1})
        req = urllib.request.Request(  # noqa: S310 (https is checked above)
            self.url,
            data=body.encode(),
            headers={
                "Content-Type": "application/json-rpc",
                "Authorization": f"Bearer {self._token}",
            },
        )
        with self._opener.open(req, timeout=TIMEOUT) as resp:
            answer = json.loads(resp.read(MAX_BYTES))
        if "error" in answer:
            err = answer["error"]
            raise RuntimeError(f"Zabbix refused {method}: {err.get('data') or err.get('message')}")
        return answer["result"]

    def items(self, names: Iterable[str]) -> dict[tuple[str, str], tuple[str, int]]:
        """{(host, item name): (last value, unix time)}, under both of the host's names."""
        rows = self.call(
            "item.get",
            {
                "output": ["name", "lastvalue", "lastclock", "value_type"],
                "selectHosts": ["host", "name"],
                "filter": {"name": sorted(set(names))},
                "monitored": True,
            },
        )
        out = {}
        for row in rows:
            value = (row["lastvalue"], int(row["lastclock"]))
            if row["value_type"] == LOG:
                value = self.last_log(row["itemid"])
            for host in row["hosts"]:
                for key in (host["host"], host["name"]):
                    out[key, row["name"]] = value
        return out

    def last_log(self, itemid: str) -> tuple[str, int]:
        """The newest line at any age. item.get forgets values older than 24 hours."""
        rows = self.call(
            "history.get",
            {
                "output": ["value", "clock"],
                "history": int(LOG),
                "itemids": [itemid],
                "sortfield": "clock",
                "sortorder": "DESC",
                "limit": 1,
            },
        )
        return (rows[0]["value"], int(rows[0]["clock"])) if rows else ("", 0)

    def find(self, names: list[str], keys: list[str]) -> list[dict]:
        """Items by exact name, and by the start of their key."""
        ask = {
            "output": ["itemid", "name", "key_", "lastvalue", "lastclock"],
            "selectHosts": ["host", "name"],
            "monitored": True,
        }
        found = self.call("item.get", {**ask, "filter": {"name": names}}) if names else []
        if keys:
            by_key = {"search": {"key_": keys}, "startSearch": True, "searchByAny": True}
            found += self.call("item.get", {**ask, **by_key})
        return found

    def hourly(self, itemids: list[str], since: int) -> dict[str, list[tuple[int, float, int]]]:
        """{itemid: [(hour, average, number of values), ...]}, oldest first."""
        out: dict[str, list] = {i: [] for i in itemids}
        if itemids:
            rows = self.call(
                "trend.get",
                {
                    "output": ["itemid", "clock", "num", "value_avg"],
                    "itemids": itemids,
                    "time_from": since,
                },
            )
            for row in rows:
                out[row["itemid"]].append(
                    (int(row["clock"]), float(row["value_avg"]), int(row["num"]))
                )
        return {i: sorted(rows) for i, rows in out.items()}

    def events(self, since: int) -> list[dict]:
        """Problems that started since then, with the time each one cleared."""
        rows = self.call(
            "event.get",
            {
                "output": ["eventid", "name", "severity", "clock", "r_eventid"],
                "selectHosts": ["name"],
                "source": 0,
                "object": 0,
                "value": 1,
                "severities": [2, 3, 4, 5],
                "time_from": since,
                "sortfield": "clock",
                "sortorder": "DESC",
                "limit": 500,
            },
        )
        cleared = [row["r_eventid"] for row in rows if row["r_eventid"] != "0"]
        ends = {}
        if cleared:
            ask = {"output": ["eventid", "clock"], "eventids": cleared}
            ends = {e["eventid"]: int(e["clock"]) for e in self.call("event.get", ask)}
        return [
            {
                "host": row["hosts"][0]["name"] if row["hosts"] else "",
                "text": row["name"],
                "severity": int(row["severity"]),
                "from": int(row["clock"]),
                "to": ends.get(row["r_eventid"]),
            }
            for row in rows
        ]

    def problems(self) -> list[dict]:
        rows = self.call(
            "trigger.get",
            {
                "output": ["description", "priority", "lastchange"],
                "selectHosts": ["name"],
                "filter": {"value": 1},
                "monitored": True,
                "skipDependent": True,
                "expandDescription": True,
                "sortfield": "priority",
                "sortorder": "DESC",
                "limit": 50,
            },
        )
        return [
            {
                "host": row["hosts"][0]["name"] if row["hosts"] else "",
                "text": row["description"],
                "severity": int(row["priority"]),
                "since": int(row["lastchange"]),
            }
            for row in rows
        ]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def split_endpoint(endpoint: str) -> tuple[str, int]:
    host, port = endpoint.rsplit(":", 1)
    return host, int(port)


def probe(endpoint: str, timeout: float = 3) -> bool:
    """Does a TCP connect work from this Pi? Two tries, so one lost packet is no outage."""
    for _ in range(2):
        try:
            with socket.create_connection(split_endpoint(endpoint), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def crl_expiry(url: str) -> datetime:
    if not url.startswith("http://"):
        raise ValueError("CRLs are fetched over plain http")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(url, timeout=TIMEOUT) as resp:
        raw = resp.read(MAX_BYTES)
    expiry = x509.load_der_x509_crl(raw).next_update_utc
    if expiry is None:
        raise ValueError("the CRL has no next update")
    return expiry


def cert_expiry(endpoint: str, server_name: str) -> datetime:
    """Read the expiry only. Verification is off so an expired certificate still answers."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection(split_endpoint(endpoint), timeout=TIMEOUT) as sock:
        with ctx.wrap_socket(sock, server_hostname=server_name) as tls:
            der = tls.getpeercert(binary_form=True)
    return x509.load_der_x509_certificate(der).not_valid_after_utc
