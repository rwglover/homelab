# Builds the three Grafana dashboards in this folder (decision 031).
# Run: python3 monitoring/grafana/build_dashboards.py, then re-import the JSON in Grafana.
# Item names match the Zabbix templates on mon01 (PFSense by SNMP, Proxmox VE by HTTP, ICMP Ping).
import json, copy, os
DS = {"type": "alexanderzobnin-zabbix-datasource", "uid": "${DS_ZABBIX}"}
INPUTS = [{"name": "DS_ZABBIX", "label": "Zabbix", "description": "Zabbix mon01", "type": "datasource",
           "pluginId": "alexanderzobnin-zabbix-datasource", "pluginName": "Zabbix"}]

def tgt(ref, host, item):
    return {"refId": ref, "datasource": DS, "queryType": "0", "schema": 13, "resultFormat": "time_series",
            "group": {"filter": "/.*/"}, "host": {"filter": host}, "application": {"filter": ""},
            "itemTag": {"filter": ""}, "item": {"filter": item}, "functions": [],
            "proxy": {"filter": ""}, "trigger": {"filter": ""}, "tags": {"filter": ""}, "macro": {"filter": ""},
            "options": {"showDisabledItems": False, "skipEmptyValues": False,
                        "disableDataAlignment": False, "useZabbixValueMapping": False}}

def problems_tgt(ref, host="/.*/", severities=None):
    t = tgt(ref, host, "")
    t.update({"queryType": "5", "showProblems": "problems", "resultFormat": "table", "evaltype": "0"})
    t["options"] = {"acknowledged": 2, "minSeverity": 0, "severities": severities or [0, 1, 2, 3, 4, 5],
                    "count": False, "limit": 100, "useTimeRange": False, "fetchHistoricalItemValue": True}
    return t

def rename(ref, name):
    return {"matcher": {"id": "byFrameRefID", "options": ref},
            "properties": [{"id": "displayName", "value": name}]}

UPDOWN = [{"type": "value", "options": {"0": {"text": "DOWN", "color": "red", "index": 0},
                                         "1": {"text": "UP", "color": "green", "index": 1}}}]
VMSTATE = [{"type": "value", "options": {"0": {"text": "Unknown", "color": "orange", "index": 0},
                                          "1": {"text": "Stopped", "color": "red", "index": 1},
                                          "2": {"text": "Running", "color": "green", "index": 2}}}]

_id = [0]
def panel(ptype, title, x, y, w, h, targets=None, defaults=None, overrides=None, options=None, desc=""):
    _id[0] += 1
    p = {"id": _id[0], "type": ptype, "title": title, "description": desc, "datasource": DS,
         "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": targets or [],
         "fieldConfig": {"defaults": defaults or {}, "overrides": overrides or []}, "options": options or {}}
    return p

def row(title, y):
    _id[0] += 1
    return {"id": _id[0], "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}

def stat_opts(calc="lastNotNull", text="value_and_name"):
    return {"reduceOptions": {"calcs": [calc], "fields": "", "values": False}, "colorMode": "background",
            "graphMode": "none", "textMode": text, "justifyMode": "center", "orientation": "auto",
            "wideLayout": True, "showPercentChange": False}

def ts_defaults(unit, **kw):
    d = {"unit": unit, "color": {"mode": "palette-classic"},
         "custom": {"drawStyle": "line", "lineWidth": 1, "fillOpacity": 15, "showPoints": "never",
                    "spanNulls": True, "axisPlacement": "auto", "gradientMode": "none",
                    "stacking": {"mode": "none", "group": "A"}, "thresholdsStyle": {"mode": "off"}}}
    d.update(kw)
    return d

TS_OPTS = {"legend": {"displayMode": "table", "placement": "bottom", "showLegend": True,
                      "calcs": ["mean", "max", "lastNotNull"]}, "tooltip": {"mode": "multi", "sort": "desc"}}

def dashboard(uid, title, panels, desc, time="now-24h", refresh="1m"):
    return {"__inputs": INPUTS,
            "__requires": [{"type": "datasource", "id": "alexanderzobnin-zabbix-datasource", "name": "Zabbix", "version": "6.13.0"},
                           {"type": "panel", "id": "alexanderzobnin-zabbix-triggers-panel", "name": "Zabbix Problems", "version": ""}],
            "uid": uid, "title": title, "description": desc, "tags": ["homelab", "phase3"],
            "editable": True, "graphTooltip": 1, "schemaVersion": 39, "version": 1,
            "time": {"from": time, "to": "now"}, "refresh": refresh, "timezone": "browser",
            "templating": {"list": []}, "annotations": {"list": []},
            "links": [{"title": "Lab dashboards", "type": "dashboards", "tags": ["homelab"], "asDropdown": False,
                       "includeVars": False, "keepTime": True}],
            "panels": panels}

# Service checks: (ref, host, item regex, label)
CHECKS = [("A", "DC01", "/^LDAP Port 389$/", "DC01 LDAP 389"),
          ("B", "CA01", "/^HTTP Port 80$/", "CA01 CRL web 80"),
          ("C", "fw01", "/^ICMP ping$/", "fw01 ping"),
          ("D", "sw01", "/^ICMP ping$/", "Switch ping"),
          ("E", "DC01", "/^ICMP ping$/", "DC01 ping"),
          ("F", "mon01", "/^Zabbix agent ping$/", "mon01 agent")]
VMS = [("A", "QEMU", "DC01"), ("B", "QEMU", "CA01"), ("C", "QEMU", "MGMT01"), ("D", "QEMU", "ROOTCA01"),
       ("E", "QEMU", "change-dev01"), ("F", "LXC", "ops01"), ("G", "LXC", "mon01")]

# ---------------- 1. Uptime ----------------
_id[0] = 0
P = [row("Right now", 0)]
P.append(panel("stat", "Services", 0, 1, 18, 5,
               [tgt(r, h, i) for r, h, i, _ in CHECKS],
               {"mappings": UPDOWN, "thresholds": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "green", "value": 1}]}},
               [rename(r, n) for r, h, i, n in CHECKS], stat_opts(),
               "Zabbix simple checks and ICMP from mon01. These go red within about a minute when a VM is paused, even though Proxmox still says Running."))
P.append(panel("stat", "pve01 node", 18, 1, 6, 5,
               [tgt("A", "pve01", "/^Node \\[pve01\\]: Status$/")],
               {"mappings": [{"type": "value", "options": {"10": {"text": "Online", "color": "green", "index": 0}}}],
                "thresholds": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "green", "value": 10}]}},
               [rename("A", "pve01")], stat_opts()))
P.append(panel("alexanderzobnin-zabbix-triggers-panel", "Active problems", 0, 6, 24, 8,
               [problems_tgt("A")], desc="Open problems from Zabbix, including the syslog and backup triggers."))
P.append(panel("stat", "VM and container state (Proxmox)", 0, 14, 24, 4,
               [tgt(r, "pve01", "/^Node \\[pve01\\]: %s \\[%s\\]: Status$/" % (k, n)) for r, k, n in VMS],
               {"mappings": VMSTATE, "thresholds": {"mode": "absolute", "steps": [{"color": "text", "value": None}]}},
               [rename(r, n) for r, k, n in VMS] +
               [{"matcher": {"id": "byFrameRefID", "options": "D"},
                 "properties": [{"id": "mappings", "value": [{"type": "value", "options": {
                     "1": {"text": "Stopped (expected)", "color": "blue", "index": 0},
                     "2": {"text": "Running (power off when done)", "color": "orange", "index": 1}}}]}]},
                {"matcher": {"id": "byFrameRefID", "options": "C"},
                 "properties": [{"id": "mappings", "value": [{"type": "value", "options": {
                     "1": {"text": "Stopped", "color": "blue", "index": 0},
                     "2": {"text": "Running", "color": "green", "index": 1}}}]}]}],
               stat_opts(), "Proxmox reports a paused VM as Running, so trust the Services row for liveness. ROOTCA01 is the offline root and should be stopped."))
P.append(row("History", 18))
P.append(panel("stat", "Availability over the selected range", 0, 19, 24, 4,
               [tgt(r, h, i) for r, h, i, _ in CHECKS],
               {"unit": "percentunit", "decimals": 2, "min": 0, "max": 1,
                "thresholds": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "orange", "value": 0.99}, {"color": "green", "value": 0.999}]}},
               [rename(r, n) for r, h, i, n in CHECKS], stat_opts("mean"),
               "Average of the 0/1 checks. Change the time picker to 7 or 30 days."))
P.append(panel("state-timeline", "Up / down timeline", 0, 23, 24, 7,
               [tgt(r, h, i) for r, h, i, _ in CHECKS],
               {"mappings": UPDOWN, "custom": {"fillOpacity": 80, "lineWidth": 0},
                "thresholds": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "green", "value": 1}]}},
               [rename(r, n) for r, h, i, n in CHECKS],
               {"showValue": "never", "mergeValues": True, "alignValue": "left", "rowHeight": 0.8,
                "legend": {"showLegend": False}}))
P.append(panel("stat", "Uptime", 0, 30, 24, 4,
               [tgt("A", "pve01", "/^Node \\[pve01\\]: Uptime$/"), tgt("B", "mon01", "/^System uptime$/")] +
               [tgt(chr(67 + n), "pve01", "/^Node \\[pve01\\]: QEMU \\[%s\\]: Uptime$/" % v) for n, v in enumerate(["DC01", "CA01"])],
               {"unit": "s", "decimals": 0, "thresholds": {"mode": "absolute", "steps": [{"color": "blue", "value": None}]}},
               [rename("A", "pve01"), rename("B", "mon01"), rename("C", "DC01"), rename("D", "CA01")],
               dict(stat_opts(), colorMode="value")))
uptime = dashboard("rwg-lab-uptime", "Lab uptime", P, "Is everything up? Home dashboard. Decision 031.")

# ---------------- 2. Bandwidth ----------------
_id[0] = 0
def ifq(ref, ifname):
    return tgt(ref, "fw01", "/^Interface \\[%s\\(\\)\\]: Bits (received|sent)$/" % ifname.replace(".", "\\."))
MIRROR = {"matcher": {"id": "byRegexp", "options": ".*sent.*"},
          "properties": [{"id": "custom.transform", "value": "negative-Y"}]}
RENAME_IF = {"id": "renameByRegex", "options": {"regex": ".*Interface \\[(.*)\\(\\)\\]: Bits (received|sent).*", "renamePattern": "$1 $2"}}
def bw(title, x, y, w, h, targets, desc=""):
    p = panel("timeseries", title, x, y, w, h, targets, ts_defaults("bps"), [MIRROR], TS_OPTS,
              desc or "Received is above zero, sent is below. Seen from fw01's side of the interface.")
    p["transformations"] = [RENAME_IF]
    return p
P = [row("Internet", 0)]
P.append(bw("WAN (re1)", 0, 1, 16, 8, [ifq("A", "re1")],
            "fw01 re1, the upstream link. Received = download into the lab."))
s = panel("stat", "WAN peak and average", 16, 1, 8, 8, [ifq("A", "re1")],
          {"unit": "bps", "thresholds": {"mode": "absolute", "steps": [{"color": "blue", "value": None}]}},
          [], dict(stat_opts("max"), colorMode="value", textMode="value_and_name"))
s["options"]["reduceOptions"]["calcs"] = ["max", "mean"]
s["transformations"] = [RENAME_IF]
P.append(s)
P.append(row("VLANs", 9))
P.append(bw("Management LAN (re0, untagged)", 0, 10, 12, 7, [ifq("A", "re0")],
            "re0 is also the parent of the VLAN subinterfaces, so its counters may include their tagged traffic. Don't add it to the VLAN panels."))
P.append(bw("VLAN 20 SERVERS (re0.20)", 12, 10, 12, 7, [ifq("A", "re0.20")]))
P.append(bw("VLAN 30 CLIENTS (re0.30)", 0, 17, 12, 7, [ifq("A", "re0.30")]))
P.append(bw("VLAN 40 DMZ (re0.40)", 12, 17, 12, 7, [ifq("A", "re0.40")]))
P.append(row("Tunnels", 24))
t = bw("Cloud tunnel to gw01 (tun_wg1)", 0, 25, 12, 7, [ifq("A", "tun_wg1")],
       "Site-to-site WireGuard to Vultr. AD replication with DC02 and the nightly restic upload from DC01 (03:30) show here.")
P.append(t)
P.append(bw("Remote admin WireGuard (tun_wg0)", 12, 25, 12, 7, [ifq("A", "tun_wg0")]))
P.append(row("Hosts", 32))
p = panel("timeseries", "change-dev01 network", 0, 33, 12, 7,
          [tgt("A", "pve01", "/^Node \\[pve01\\]: QEMU \\[change-dev01\\]\\[ens18\\]: Network (input|output) speed \\(in bps\\)$/")],
          ts_defaults("bps"), [{"matcher": {"id": "byRegexp", "options": ".*output.*"},
                                "properties": [{"id": "custom.transform", "value": "negative-Y"}]}], TS_OPTS,
          "Only VMs with the QEMU guest agent report per-NIC traffic. Today that is change-dev01.")
p["transformations"] = [{"id": "renameByRegex", "options": {"regex": ".*Network (input|output).*", "renamePattern": "$1"}}]
P.append(p)
P.append(panel("timeseries", "mon01 network (eth0)", 12, 33, 12, 7,
               [tgt("A", "mon01", "/^Interface eth0: Bits (received|sent)$/")],
               ts_defaults("bps"), [MIRROR], TS_OPTS, "Polling, syslog and Grafana traffic on mon01 itself."))
bandwidth = dashboard("rwg-lab-bandwidth", "Lab bandwidth", P,
                      "Traffic per fw01 interface (SNMPv3). The GS308E switch has no SNMP, so traffic that stays inside one VLAN isn't counted. Decision 031.")

# ---------------- 3. Disk ----------------
_id[0] = 0
PCT_TH = {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 80}, {"color": "red", "value": 90}]}
P = [row("pve01 storage", 0)]
STORES = [("A", "pve01", "/^Node \\[pve01\\]: Storage \\[local\\]: Utilization$/", "local (ISOs, templates, backups)"),
          ("B", "pve01", "/^Node \\[pve01\\]: Storage \\[local-lvm\\]: Utilization$/", "local-lvm (VM disks)"),
          ("C", "pve01", "/^Node \\[pve01\\]: Disk utilization$/", "pve01 root /")]
P.append(panel("gauge", "Used %", 0, 1, 12, 7, [tgt(r, h, i) for r, h, i, _ in STORES],
               {"unit": "percent", "min": 0, "max": 100, "decimals": 1, "thresholds": PCT_TH},
               [rename(r, n) for r, h, i, n in STORES],
               {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                "showThresholdMarkers": True, "showThresholdLabels": False, "orientation": "auto"}))
USED = [("A", "pve01", "/^Node \\[pve01\\]: Storage \\[local\\]: (Used|Total)$/"),
        ("B", "pve01", "/^Node \\[pve01\\]: Storage \\[local-lvm\\]: (Used|Total)$/")]
p = panel("stat", "Used / total", 12, 1, 12, 7, [tgt(r, h, i) for r, h, i in USED],
          {"unit": "bytes", "decimals": 1, "thresholds": {"mode": "absolute", "steps": [{"color": "blue", "value": None}]}},
          [], dict(stat_opts(), colorMode="value", textMode="value_and_name"))
p["transformations"] = [{"id": "renameByRegex", "options": {"regex": ".*Storage \\[(.*)\\]: (Used|Total).*", "renamePattern": "$1 $2"}}]
P.append(p)
p = panel("timeseries", "Storage used % over time (watch the slope)", 0, 8, 24, 8,
          [tgt(r, h, i) for r, h, i, _ in STORES],
          ts_defaults("percent", min=0, max=100, thresholds=PCT_TH), [rename(r, n) for r, h, i, n in STORES], TS_OPTS,
          "Set the time picker to 30 days to see the growth rate. backup1/backup2 appear here once the backup drives exist (decision 017).")
p["fieldConfig"]["defaults"]["custom"]["thresholdsStyle"] = {"mode": "line+area"}
P.append(p)
P.append(row("Guests", 16))
GUEST = [("A", "pve01", "/^Node \\[pve01\\]: LXC \\[mon01\\]: Disk utilization$/", "mon01 (CT 111)"),
         ("B", "pve01", "/^Node \\[pve01\\]: LXC \\[ops01\\]: Disk utilization$/", "ops01 (CT 110)"),
         ("C", "mon01", "/^FS \\[\\/\\]: Space: Used, in %$/", "mon01 / (agent)")]
P.append(panel("bargauge", "Container disks used %", 0, 17, 12, 7, [tgt(r, h, i) for r, h, i, _ in GUEST],
               {"unit": "percent", "min": 0, "max": 100, "decimals": 1, "thresholds": PCT_TH},
               [rename(r, n) for r, h, i, n in GUEST],
               {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                "displayMode": "gradient", "orientation": "horizontal", "showUnfilled": True, "valueMode": "color"},
               "mon01 holds the Zabbix database, Grafana and /var/log/remote (30 days). It is the one most likely to fill."))
p = panel("bargauge", "change-dev01 filesystems used", 12, 17, 12, 7,
          [tgt("A", "pve01", "/^Node \\[pve01\\]: QEMU \\[change-dev01\\]\\[.*\\]: Filesystem used$/")],
          {"unit": "bytes", "decimals": 1, "thresholds": {"mode": "absolute", "steps": [{"color": "blue", "value": None}]}},
          [], {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
               "displayMode": "basic", "orientation": "horizontal", "showUnfilled": True, "valueMode": "color"},
          "From the QEMU guest agent. Windows VMs (DC01, CA01, MGMT01) have no guest agent or Zabbix agent, so their C: drives aren't visible yet (Tier 0 change, T-Bone's call).")
p["transformations"] = [{"id": "renameByRegex", "options": {"regex": ".*\\]\\[(.*)\\]: Filesystem used.*", "renamePattern": "$1"}}]
P.append(p)
P.append(panel("timeseries", "mon01 disk used % over time", 0, 24, 24, 7, [GUEST and tgt("A", "pve01", GUEST[0][2])],
               ts_defaults("percent", min=0, max=100, thresholds=PCT_TH), [rename("A", "mon01 (CT 111)")], TS_OPTS))
disk = dashboard("rwg-lab-disk", "Lab disk", P, "pve01 storage pools and guest disks from the Proxmox API. Decision 031.", time="now-7d", refresh="5m")

out = os.path.dirname(os.path.abspath(__file__))
for name, d in [("lab-uptime", uptime), ("lab-bandwidth", bandwidth), ("lab-disk", disk)]:
    with open(os.path.join(out, name + ".json"), "w") as f:
        json.dump(d, f, indent=2); f.write("\n")
print("ok")
