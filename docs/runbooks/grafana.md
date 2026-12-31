# Runbook: Grafana dashboards on mon01

Roadmap Phase 3 ("See"), item 4. Decision [031](../decisions.md).

**Done when:** https://mon01.lab.rwglover.com/grafana/ shows the Lab uptime, Lab bandwidth and Lab disk dashboards with live data, and pausing CA01 turns its tile red while Proxmox still says Running.

| Part | What | Where | Time |
|---|---|---|---|
| 1 | Install Grafana from Grafana's apt repository | bash on mon01 | 5 min |
| 2 | Bind to 127.0.0.1, serve from /grafana/, start, change the admin password | bash on mon01, browser | 5 min |
| 3 | Zabbix plugin and data source | bash on mon01, Grafana UI | 10 min |
| 4 | Import the three dashboards | Grafana UI | 5 min |
| 5 | Pause test | bash on pve01, Grafana UI | 5 min |

Open the mon01 shell with `pct enter 111` (bash on pve01). You are root there, with no `sudo` or `curl`.

## Part 1: Install Grafana (bash, mon01)

```bash
mkdir -p /etc/apt/keyrings
wget -O /etc/apt/keyrings/grafana.asc https://apt.grafana.com/gpg-full.key
chmod 644 /etc/apt/keyrings/grafana.asc
echo "deb [signed-by=/etc/apt/keyrings/grafana.asc] https://apt.grafana.com stable main" > /etc/apt/sources.list.d/grafana.list
apt-get update && apt-get install -y grafana
dpkg-query -W grafana
```

Don't start it yet: out of the box it listens on every address.

## Part 2: Settings and first start (bash, mon01)

The settings go in as `GF_*` environment variables, which override `grafana.ini`, so package upgrades don't fight a hand-edited file.

```bash
cat >> /etc/default/grafana-server <<'EOT'
GF_SERVER_HTTP_ADDR=127.0.0.1
GF_SERVER_HTTP_PORT=3000
GF_SERVER_DOMAIN=mon01.lab.rwglover.com
GF_SERVER_ROOT_URL=https://mon01.lab.rwglover.com/grafana/
GF_SERVER_SERVE_FROM_SUB_PATH=true
GF_SECURITY_COOKIE_SECURE=true
GF_USERS_ALLOW_SIGN_UP=false
GF_AUTH_ANONYMOUS_ENABLED=false
GF_ANALYTICS_REPORTING_ENABLED=false
EOT
systemctl daemon-reload && systemctl enable --now grafana-server
sleep 15; ss -ltn | grep 3000
```

**Check:** `127.0.0.1:3000`, never `*:3000`. Caddy already sends `/grafana/*` to it ([Caddyfile](../../monitoring/mon01/Caddyfile)). Open https://mon01.lab.rwglover.com/grafana/ (with the trailing slash), sign in as `admin` / `admin` and set a new password at once. Keep it in the password manager as "mon01 Grafana admin".

## Part 3: Zabbix plugin and data source

```bash
grafana cli plugins install alexanderzobnin-zabbix-app && systemctl restart grafana-server
```

In Grafana: **Administration > Plugins and data > Plugins > Zabbix > Enable**. Then **Connections > Data sources > Add > Zabbix**:

- Name `Zabbix mon01`, URL `http://127.0.0.1:8080/api_jsonrpc.php`
- Auth type **API token**: the `grafana-dashboards` token from [mon01 runbook](mon01-zabbix.md) Part 7 (read-only role, `*.get` methods only).

**Check:** Save & test shows the Zabbix API version (8.0.x).

The `grafana` Zabbix user only sees host groups that its user group (`Grafana readers`) can read. When a host goes into a new group, add that group there with **Read**, or its panels show "No data".

## Part 4: Import the dashboards (Grafana UI)

**Dashboards > New > Import**, upload each file from [`monitoring/grafana/`](../../monitoring/grafana/) and pick `Zabbix mon01` as the data source:

| File | Shows | Data |
|---|---|---|
| `lab-uptime.json` | Up/down tiles, open Zabbix problems, VM state, availability %, timeline, uptime | Simple checks (DC01 TCP 389, CA01 TCP 80), ICMP, Proxmox API |
| `lab-bandwidth.json` | WAN, Management LAN, each VLAN, both WireGuard tunnels, change-dev01, mon01 | fw01 SNMPv3 interface counters [026], Proxmox API |
| `lab-disk.json` | `local` and `local-lvm` used %, used/total, trend, container disks, change-dev01 filesystems | Proxmox API, mon01 agent |

Set **Administration > General > Default preferences > Home dashboard** to Lab uptime.

To change a dashboard, edit `monitoring/grafana/build_dashboards.py`, run it, and re-import the JSON with "Overwrite". Keep the repo the source of truth.

## Part 5: Pause test (bash, pve01)

```bash
qm suspend 102
```

Within 1 to 2 minutes the **CA01 CRL web 80** tile goes red and `CA01 HTTP 80 down` shows in Active problems, while the VM state tile still says Running. Then:

```bash
qm resume 102
```

## Gaps on purpose

- The GS308E has no SNMP, so traffic that stays inside one VLAN isn't counted [026].
- DC01 and CA01 have no guest agent or Zabbix agent, so their C: drives aren't on the Disk dashboard. MGMT01 has the guest agent [024]; whether its C: drive shows up hasn't been checked. Adding an agent is a Tier 0 change and needs its own decision.
- DC02 and gw01 aren't polled (would need a new tun_wg1 rule).

## Troubleshooting

- **Bandwidth panels say "No data" but Uptime works:** check **Zabbix > Monitoring > Latest data** for fw01. On 2026-12-28 every fw01 SNMP item stopped with `cannot read from session: Bad parse of ASN.1 type`, while a hand `snmpget` from mon01 with the same user worked. Re-entering both SNMPv3 passphrases on the fw01 host's SNMP interface (watch for password-manager autofill) and `systemctl restart zabbix-server` fixed it.
