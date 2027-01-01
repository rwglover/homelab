# Rack console

A 9 inch touchscreen in the rack that shows the lab as a live metro map, with seven more screens behind it. A Raspberry Pi 5 drives it. The frame uses the colors of the Colorado flag.

- **Map**: each network is a line and each machine is a station. Trains move with the real traffic on fw01's interfaces. A machine that stops answering turns red and the top bar says so in words. It opens in 3D: drag to turn it. **Flat map** switches to the 2D version, and the screen remembers the choice. Tap a station for its checks, or a line name for the last hour of traffic.
- **Capacity**: pve01's processor and memory, memory per machine, and how full each disk is. Once Zabbix has enough days of history it says when a disk fills up at the current rate.
- **Night**: what happened between 22:00 and 07:00: alerts, backups, and machines that stopped answering the Pi.
- **Security**: connections fw01 blocked, failed sign-ins and account lockouts over the last 24 full hours, next to a usual day.
- **Rack**: the front of the rack with a light per device. Tap one for its checks.
- **Timetable**: when each backup runs next and how the last one went, plus the expiry of the CRLs and web certificates.
- **Problems**: what Zabbix has open. Tap one to jump to its station.
- **Drill**: Network+ subnetting questions, with the reason behind each answer.

After two minutes without a tap (five in Drill) it goes back to the map. It dims at night, and lights up by itself if something goes down.

Status: built and tested with sample data, not installed yet (decision 034). Setup: [runbook](../docs/runbooks/rack-console.md).

## Design

| Choice | Why |
|---|---|
| Runs on the Pi, not on mon01 | mon01 is a container on pve01. If pve01 dies, Zabbix and Grafana go with it. The Pi keeps running and says so. |
| Two sources: Zabbix, and the Pi's own TCP checks | Zabbix has the detail. The Pi's checks still work when Zabbix doesn't, and show when the two disagree. |
| A machine nobody checks says "No check yet" | gw01, DC02 and RWGCMD01 have no liveness check in Zabbix. The map doesn't pretend they are up. |
| Own Zabbix user and token, five `get` methods | The Pi sits in the open. If it walks off, delete one token and nothing else breaks. |
| Python standard library plus `python3-cryptography` from apt | No pip on the Pi, so automatic OS updates cover the lot, once the runbook check passes. |
| Web server on 127.0.0.1 only | Nothing on the network can open the console. |
| Cage and Chromium, no desktop | Cage shows one program and nothing behind it. A browser policy blocks every other address. |

3D uses [three.js](https://threejs.org) 0.187.0 (MIT), kept unmodified in `static/three/`, so nothing loads from outside. If the browser has no WebGL, or draws under 8 frames a second for 5 seconds, the map goes flat by itself.

Lines, stations, jobs, disks, counters and rack slots are all in [`network.toml`](network.toml). To add a machine, add a `[[station]]` block with its place on the map and its Zabbix item.

## Preview and tests

Bash, from the repo root:

```bash
python3 console/preview/build.py /tmp/preview   # sample data only
python3 -m http.server -d /tmp/preview 8099     # then open http://localhost:8099
cd console && pip install -r requirements-dev.txt && pytest && ruff check .
```

## Known limits

- The rack is not built yet. Its order on the screen is a placeholder until `confirmed = true` is set under `[rack]` in `network.toml`.
- Security stays empty until the Zabbix template from the runbook is imported. Most blocked connections are noise from the upstream network, so read that number against a usual day.
- The Pi keeps its own list of outages in memory. After a restart, Night says from when it was watching.
- How smoothly the Pi 5 draws the 3D map is not measured yet.
- fw01 counts Management traffic on `re0`, the port all VLANs share, so that line can include VLAN traffic too.
- MGMT01 and change-dev01 are checked through Proxmox only, and Proxmox calls a paused VM "running".
- Dimming is done in the picture. The panel's backlight only changes with the buttons on its back.
