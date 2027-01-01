# Runbook: rack console (console01)

A Raspberry Pi 5 and a 9 inch touchscreen in the rack. Decision [034](../decisions.md). What it shows: [console/README.md](../../console/README.md).

**Done when:** the map says "Good service on all lines" with live data, a tap opens a station, and it comes back by itself after the Pi is unplugged and plugged in again.

> Not run yet. The app is tested with sample data. The kiosk and firewall steps come from documentation and still have to be proven on the real Pi.

| Part | What | Where | Time |
|---|---|---|---|
| 1 | Connect the hardware | The rack | 15 min |
| 2 | Write the SD card | RWGCMD01 | 10 min |
| 3 | Address and firewall rules | fw01 web UI | 15 min |
| 4 | Zabbix user, token and counters | Zabbix web UI | 15 min |
| 5 | Install | PowerShell on RWGCMD01, bash on console01 | 15 min |
| 6 | Test | The screen | 10 min |

## Part 1: Hardware

- **Video:** the Pi 5 has micro-HDMI and the screen comes with a full-size HDMI cable, so you need a micro-HDMI to HDMI cable or adapter. Use the Pi's HDMI0 port, next to USB-C power.
- **Touch:** USB from the screen's `Type-C1` port to any USB port on the Pi.
- **Power:** the official 27 W USB-C supply for the Pi, and a separate 5 V, 2 A supply on the screen's `Type-C2` port. The screen draws up to 10 W.
- **Network:** cable to an untagged Management port on sw01.
- **Cooling:** the Pi 5 needs a fan or an active cooler in a closed rack.

## Part 2: SD card

In Raspberry Pi Imager: Raspberry Pi 5, **Raspberry Pi OS Lite (64-bit)**. In its settings: hostname `console01`, your time zone (the backup times on the screen use it), a user of your own, SSH on with **public key only**, Wi-Fi left empty.

## Part 3: Address and firewall rules

First check that 172.20.10.32 is free: it must not be in Status > DHCP Leases, and `ping 172.20.10.32` from RWGCMD01 must fail.

**3.1** DHCP server, LAN: add a static mapping for the Pi's MAC address, IP `172.20.10.32`, hostname `console01`, description `Rack console Pi (decision 034)`.

**3.2** Firewall > Aliases:

| Name | Type | Values | Description |
|---|---|---|---|
| `CONSOLE01` | Host | 172.20.10.32 | Rack console Pi |
| `PRIVATE_NETS` | Network | 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 | All private addresses. Use the existing alias if fw01 already has one like it |
| `CONSOLE_FW_PORTS` | Port | 53, 443 | DNS and the web certificate check |

**3.3** Firewall > Rules > LAN, in this order, above every other pass rule on LAN (the first match wins):

| Action | Protocol | Source | Destination | Port | Description |
|---|---|---|---|---|---|
| Pass | TCP/UDP | `CONSOLE01` | LAN address | `CONSOLE_FW_PORTS` | console01 to fw01: DNS and certificate check (decision 034) |
| Pass | TCP | `CONSOLE01` | 172.20.20.11 | 80 | console01 to CA01: CRLs (decision 034) |
| Reject | Any | `CONSOLE01` | This Firewall (self) | Any | console01 to anything else on fw01 (decision 034) |
| Reject | Any | `CONSOLE01` | `PRIVATE_NETS` | Any | console01 to any other private address (decision 034) |

All four are IPv4. If the LAN has an IPv6 pass rule, add an IPv6 reject for the Pi too. The anti-lockout rule (System > Advanced > Admin Access) sits above these if it is on, and lets the whole LAN reach fw01's admin ports on its LAN address.

pve01 and mon01 are on the same network as the Pi, so fw01 doesn't see or filter that traffic.

## Part 4: Zabbix user, token and counters

In the Zabbix web UI, the same way as the Grafana user ([mon01 runbook](mon01-zabbix.md), Part 7), but its own:

- **Role** `Console read-only`, type User. API access on, allow list `item.get`, `history.get`, `trend.get`, `event.get`, `trigger.get`. Untick every action.
- **Group** `Console readers`, frontend access Disabled, Read on the same host groups as `Grafana readers`.
- **User** `console`, that group and role, a long random password nobody keeps.
- **API token** for user `console`, named `console01`, with an expiry date one year out. Keep it in the password manager.

Then the counters for the Security screen. Import [zabbix-security-counts.yaml](../../monitoring/mon01/zabbix-security-counts.yaml) under Data collection > Templates, and link the template `RWG security counts` to the host `mon01`. It only counts lines in the logs mon01 already receives, and raises no alerts.

## Part 5: Install

Copy the folder (PowerShell on RWGCMD01, in the homelab repo):

```powershell
scp -r console "YOURUSER@172.20.10.32:"
```

Then on the Pi (bash on console01):

```bash
sudo bash ~/console/deploy/install.sh
```

Put the root and issuing CA certificates, in PEM, in `/etc/console/lab-ca-chain.pem`. It is the same file as `/etc/portal/lab-ca-chain.pem` on mon01, and it is public. Then add the token and restart:

```bash
sudo nano /etc/console/console.env
sudo systemctl restart console
```

## Part 6: Test

1. The top bar says "Good service on all lines". If it says "No data from Zabbix", read the reason with `journalctl -u console -n 20` (bash on console01).
2. Tap DC01. Its sheet opens and shows the check from mon01.
3. Watch the 3D map for a minute and drag it. If it stutters, tap **Flat map**.
4. Tap the WAN line name and compare it with the WAN panel in Grafana.
5. Unplug the Pi and plug it in again. The map comes back without a keyboard.
6. From the Pi (bash), `nc -zvw3 172.20.20.10 389` must fail. DC01 answers mon01 on that port, so a refusal comes from fw01, and the last reject rule's counter goes up. Try `172.20.20.12 22` and `172.31.20.4 22` too.
7. Automatic updates: `apt-cache policy chromium` shows the archive it came from (`o=`), and `sudo unattended-upgrade --dry-run --debug` must list that same origin as allowed. If not, correct `/etc/apt/apt.conf.d/52console-upgrades`.
8. Open **Security** an hour after linking the template. For the first day it says how many hours are missing. "No logs from ..." means that machine has stopped sending its log to mon01. If a row says "Not counted yet", look at that item on host `mon01` under Monitoring > Latest data. On mon01 (bash), `grep -c ',match,block,' /var/log/remote/fw01/$(date +%F).log` must be above zero. If it isn't, the pattern in the template doesn't fit fw01's log lines.
9. Open **Rack**. Put the real order in `[rack]` in `console/network.toml`, top to bottom, and set `confirmed = true`.

To update later, copy the folder and run `install.sh` again. If the Pi is lost or stolen, delete the `console01` token in Zabbix.
