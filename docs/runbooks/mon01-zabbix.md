# Runbook: mon01, the Zabbix monitoring server

Roadmap Phase 3 ("See"), item 1. Decision [025](../decisions.md).

**Done when:** https://mon01.lab.rwglover.com opens from RWGCMD01 with a trusted certificate, pve01 data arrives through the read-only token, and the CA01 TCP 80 check goes red while CA01 is paused.

| Part | What | Where | Time |
|---|---|---|---|
| 1 | Check the ID and address are free | bash on pve01 | 5 min |
| 2 | Create the container | bash on pve01 | 10 min |
| 3 | Install PostgreSQL and Zabbix 8.0 | bash on mon01 | 20 min |
| 4 | Caddy with a temporary certificate, setup wizard | bash on mon01, browser | 15 min |
| 5 | DNS name | fw01 web UI | 5 min |
| 6 | CA01 certificate | mon01, CA01 | 30 min |
| 7 | Users, tokens and the Grafana API role | pve01, Zabbix UI | 20 min |
| 8 | First hosts and the pause test | Zabbix UI, pve01 | 30 min |
| 9 | Move the ops portal onto mon01 (only after a week of mon01 running cleanly) | pve01, mon01, fw01 | 30 min |

| Setting | Value |
|---|---|
| Container | 111 `mon01`, unprivileged, nesting on, start at boot |
| Size | 2 vCPU, 3072 MB RAM, 512 MB swap, 24 GB on `local-lvm` |
| OS | Debian 13 (same template as ops01) |
| Network | `vmbr0` untagged (Management LAN), 172.20.10.31/24, gateway and DNS 172.20.10.1 |
| Software | Zabbix 8.0 LTS server, frontend and agent 2; PostgreSQL 17; nginx on 127.0.0.1:8080; Caddy on 443 |

> Open the mon01 shell with `pct enter 111` (bash on pve01). You are root there, and the Debian template has no `sudo` or `curl`, so commands use `runuser` and `wget`.
>
> Paste one code block at a time and check its output. When a block starts with `read -rs`, paste that line alone, then the secret, then the rest: pasted all at once, `read` swallows the next line.

---

## Part 1: Check the ID and address are free (bash, pve01)

```bash
pct list; qm list
ping -c 2 172.20.10.31
pveam list local | grep debian-13
```

Good: no 111 in either list, the ping gets no reply, and one `debian-13-standard_...` template is listed. 172.20.10.31 is outside the DHCP pool (.100 to .200).

## Part 2: Create the container (bash, pve01)

Put the whole first column of the template line from Part 1 (it starts `local:vztmpl/`) in place of `TEMPLATE_VOLID`. `--password` asks for mon01's root password; save it in the password manager.

```bash
pct create 111 TEMPLATE_VOLID \
  --hostname mon01 --unprivileged 1 --features nesting=1 --onboot 1 \
  --cores 2 --memory 3072 --swap 512 --rootfs local-lvm:24 \
  --net0 name=eth0,bridge=vmbr0,ip=172.20.10.31/24,gw=172.20.10.1 \
  --nameserver 172.20.10.1 --searchdomain lab.rwglover.com \
  --password
pct start 111
pct enter 111
```

Check inside mon01: `ping -c 2 deb.debian.org` gets replies.

## Part 3: Install PostgreSQL and Zabbix 8.0 (bash, mon01)

**3.1 Updates, locale, time zone:**

```bash
apt update && apt full-upgrade -y
apt install -y locales wget ca-certificates
sed -i 's/^# *en_US.UTF-8/en_US.UTF-8/' /etc/locale.gen && locale-gen
timedatectl set-timezone America/Denver
```

**3.2 Zabbix repository and packages:**

```bash
cd /root
wget https://repo.zabbix.com/zabbix/8.0/release/debian/pool/main/z/zabbix-release/zabbix-release_latest_8.0+debian13_all.deb
dpkg -i zabbix-release_latest_8.0+debian13_all.deb
apt update
apt install -y postgresql zabbix-server-pgsql zabbix-frontend-php php8.4-pgsql \
  zabbix-nginx-conf zabbix-sql-scripts zabbix-agent2
```

**3.3 Database.** Make a password and keep it on screen for 3.4 and Part 4 (also save it in the password manager):

```bash
openssl rand -hex 18
runuser -u postgres -- createuser --pwprompt zabbix
runuser -u postgres -- createdb -O zabbix zabbix
zcat /usr/share/zabbix/sql-scripts/postgresql/server.sql.gz | runuser -u zabbix -- psql -q zabbix
```

**3.4 Point the server at the database, and keep it and the agent on localhost.** Open the file with `nano /etc/zabbix/zabbix_server.conf`, find the line `# DBPassword=`, change it to `DBPassword=` followed by the password (no `#`), save with Ctrl+O, Enter, Ctrl+X. Editing in nano keeps the password out of bash history. Then:

```bash
grep -c '^DBPassword=.' /etc/zabbix/zabbix_server.conf
echo 'ListenIP=127.0.0.1' >> /etc/zabbix/zabbix_server.conf
echo 'ListenIP=127.0.0.1' >> /etc/zabbix/zabbix_agent2.conf
chmod 600 /etc/zabbix/zabbix_server.conf && chown zabbix:zabbix /etc/zabbix/zabbix_server.conf
```

Good: the `grep` prints `1`.

**3.5 nginx on localhost only, PHP time zone:**

```bash
sed -i 's/^#\? *listen .*8080;/        listen 127.0.0.1:8080;/' /etc/zabbix/nginx.conf
sed -i 's/^#\? *server_name .*;/        server_name mon01.lab.rwglover.com;/' /etc/zabbix/nginx.conf
grep -nE 'listen|server_name' /etc/zabbix/nginx.conf
echo 'php_value[date.timezone] = America/Denver' >> /etc/zabbix/php-fpm.conf
rm -f /etc/nginx/sites-enabled/default
systemctl enable --now zabbix-server zabbix-agent2 nginx php8.4-fpm
systemctl restart nginx php8.4-fpm
ss -tlnp | grep -E ':8080|:10051|:10050'
```

Good: all three show `127.0.0.1` (8080 nginx, 10051 server, 10050 agent), nothing on `0.0.0.0` or `*`. If 10050 shows `*`, the agent's `ListenIP` line is missing: check with `grep -n ListenIP /etc/zabbix/zabbix_agent2.conf`.

Also set the agent's name to the host name Part 8 uses: `sed -i 's/^Hostname=Zabbix server$/Hostname=mon01/' /etc/zabbix/zabbix_agent2.conf && systemctl restart zabbix-agent2`.

## Part 4: Caddy with a temporary certificate, then the setup wizard (bash, mon01)

```bash
apt install -y caddy
```

Copy [`monitoring/mon01/Caddyfile`](../../monitoring/mon01/Caddyfile) to `/etc/caddy/Caddyfile`, leaving out the `ops01.lab.rwglover.com` block at the end (Part 9 adds it, and Caddy won't start without its files), then for now change the `tls /etc/caddy/certs/...` line to `tls internal`:

```bash
sed -i 's|^\ttls /etc/caddy/certs/mon01.crt /etc/caddy/certs/mon01.key|\ttls internal|' /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile && systemctl restart caddy
```

On RWGCMD01, open https://172.20.10.31/ and accept the warning (it goes away in Part 6). Setup wizard:

- Database type PostgreSQL, host `localhost` (TCP to 127.0.0.1, password login), port `0` (default), database `zabbix`, user `zabbix`, the password from 3.3. Leave "Database TLS encryption" off (local socket only).
- Zabbix server name: `mon01`. Time zone: America/Denver.

Then sign in as `Admin` / `zabbix` and change that password at once (Users > Users > Admin > Change password).

## Part 5: DNS name (fw01 web UI)

Services > DNS Resolver > Host Overrides > Add:

- Host: `mon01`, Domain: `lab.rwglover.com`, IP: `172.20.10.31`
- Description: `mon01 Zabbix monitoring server (decision 025)`

Save, then Apply Changes.

## Part 6: CA01 certificate

Same flow as ops01 [016] and pve01 [013]: the key is made on mon01 and never leaves it.

```bash
mkdir -p /etc/caddy/certs && cd /etc/caddy/certs
openssl req -new -newkey rsa:2048 -nodes -keyout mon01.key -out mon01.req \
  -subj "/CN=mon01.lab.rwglover.com" \
  -addext "subjectAltName=DNS:mon01.lab.rwglover.com,IP:172.20.10.31"
chown root:caddy mon01.key && chmod 640 mon01.key
```

Get the request to CA01 the way it was done on 2026-12-21: a temporary fw01 rule on SERVERS (pass TCP, source 172.20.20.11, destination 172.20.10.31 port 8000, Description `TEMP CSR pull mon01 - delete`), `cp mon01.req /root/csr/ && python3 -m http.server 8000 --bind 172.20.10.31 --directory /root/csr` on mon01 (the key stays in `/etc/caddy/certs`), then in PowerShell on CA01:

```powershell
cd C:\
iwr http://172.20.10.31:8000/mon01.req -OutFile mon01.req -UseBasicParsing
certreq -submit -attrib "CertificateTemplate:WebServer" -config "$env:COMPUTERNAME\RWG Issuing CA 01" mon01.req mon01.cer
copy mon01.cer C:\PKI\mon01.crt
```

Stop the Python server, delete the temporary rule, `wget -O /etc/caddy/certs/mon01.crt http://172.20.20.11/CertEnroll/mon01.crt`, put the original `tls` line back, and restart Caddy:

```bash
sed -i 's|^\( *\)tls internal|\1tls /etc/caddy/certs/mon01.crt /etc/caddy/certs/mon01.key|' /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile && systemctl restart caddy
```

Also trust the lab CAs on mon01, because Zabbix 8.0 templates check HTTPS certificates (pve01's is from CA01). In the 2026-12-21 build the chain came from ops01 (below, bash, pve01). Once ops01 is destroyed, export `RWG Root CA` and `RWG Issuing CA 01` from RWGCMD01's certificate store as Base-64 `.cer` files instead, and put both into one `/root/lab-ca-chain.pem` on mon01:

```bash
pct pull 110 /etc/portal/lab-ca-chain.pem /root/lab-ca-chain.pem
pct push 111 /root/lab-ca-chain.pem /root/lab-ca-chain.pem
```

Then split it into one file per CA and trust them (bash, mon01):

```bash
cd /usr/local/share/ca-certificates
awk '/BEGIN CERT/{n++} n{print > ("rwg-lab-ca-" n ".crt")}' /root/lab-ca-chain.pem
for f in rwg-lab-ca-*.crt; do openssl x509 -in "$f" -noout -subject; done
update-ca-certificates
```

Good: the subjects show `RWG Root CA` and `RWG Issuing CA 01`, and `update-ca-certificates` says `2 added`.

Good: https://mon01.lab.rwglover.com opens on RWGCMD01 with no warning.

## Part 7: Users, tokens and the Grafana API role

**7.1 Proxmox token for Zabbix** (bash, pve01). Its own user, not the portal's:

```bash
pveum user add zabbix@pve --comment "mon01 Zabbix, read-only (decision 025)"
pveum acl modify / --users zabbix@pve --roles PVEAuditor
pveum user token add zabbix@pve monitor --privsep 1
pveum acl modify / --tokens 'zabbix@pve!monitor' --roles PVEAuditor
```

The token command prints the secret once. It goes only into the pve01 host's `{$PVE.TOKEN.SECRET}` macro in Zabbix (type Secret text), and the password manager.

**7.2 Grafana API role** (Zabbix UI, Users > User roles > Create):

- Name: `Grafana read-only`, User type: User
- Access to UI elements: Dashboards only (Zabbix requires at least one; the user group's Frontend access Disabled still blocks sign-in)
- API access: on. API methods: Allow list, `*.get` (`apiinfo.version` needs no login, so it isn't listed)
- Access to actions: untick all

**7.3 Group and user** (Users > User groups, then Users):

- Group `Grafana readers`: Enabled ticked, Frontend access Disabled; Host permissions: Add, select all host groups, Read.
- User `grafana`: group `Grafana readers`, role `Grafana read-only`, a random password nobody keeps.
- Users > API tokens > Create: user `grafana`, name `grafana-dashboards`, no expiry for now. Copy the token into the password manager for the Grafana thread.

## Part 8: First hosts and the pause test (Zabbix UI)

Data collection > Hosts > Create host, one per row:

| Host | Interface | Templates | Notes |
|---|---|---|---|
| `mon01` | Agent 127.0.0.1 | Linux by Zabbix agent | Rename the built-in "Zabbix server" host instead of adding a new one |
| `pve01` | none | Proxmox VE by HTTP | Macros: `{$PVE.URL.HOST}` = `pve01.lab.rwglover.com`, `{$PVE.TOKEN.ID}` = `zabbix@pve!monitor`, `{$PVE.TOKEN.SECRET}` = token (Secret text) |
| `fw01` | SNMP 172.20.10.1 (SNMP runbook, decision 026) | ICMP Ping | SNMP template added by the SNMP runbook |
| `sw01-gs308e` | Agent 172.20.10.x (switch address) | ICMP Ping | No SNMP on this model |
| `DC01` | Agent 172.20.20.10 | ICMP Ping | Plus a simple check item `net.tcp.service[ldap,,389]` |
| `CA01` | Agent 172.20.20.11 | ICMP Ping | Plus a simple check item `net.tcp.service[http,,80]` |

After adding pve01, its discovery rules first run up to an hour later and can show a stale 401. Run Items > `Cluster: Get node data` and `Cluster: Get user data` > Execute now, then Discovery > all rules > Execute now.

On the Global view dashboard, delete the Geomap widget: OpenStreetMap blocks tiles when no referrer is sent, and Caddy sends `no-referrer`.

The agent interfaces on fw01, the switch, DC01 and CA01 are placeholders for ICMP and simple checks only; no agent is installed on them.

**Firewall check (fw01):** mon01 needs ICMP to DC01 and CA01, TCP 389 to DC01 and TCP 80 to CA01. Look at Status > System Logs > Firewall after adding the hosts. If those show as blocked, add an alias and one rule on the LAN interface:

- Alias Name: `MON01`, Description: `mon01 Zabbix monitoring server 172.20.10.31`, Host `172.20.10.31`
- Alias Name: `MON01_TCP`, Description: `Ports mon01 checks in SERVERS: LDAP 389, HTTP 80`, Ports `389 80`
- Alias Name: `MON01_TARGETS`, Description: `SERVERS hosts mon01 checks: DC01, CA01`, Hosts `172.20.20.10` `172.20.20.11`
- Rule (LAN, pass, TCP): source `MON01`, destination `MON01_TARGETS`, port `MON01_TCP`. Description: `mon01 service checks to DC01 and CA01 (decision 025)`
- Rule (LAN, pass, ICMP echo request): source `MON01`, destination `MON01_TARGETS`. Description: `mon01 ping to DC01 and CA01 (decision 025)`

ICMP can also be blocked by Windows Firewall on DC01 and CA01. Don't open it there for this (they are Tier 0); the TCP checks are the real signal, and the ICMP items can be disabled if they stay red.

**Pause test** (bash, pve01, done by you, not an agent): use CA01, not DC01, so AD and DNS keep running. `qm suspend 102`, wait 3 minutes, check that Zabbix shows a problem for CA01 TCP 80 while Proxmox still lists 102 as running, then `qm resume 102`. Then resync CA01's clock (PowerShell on CA01: `w32tm /resync`).

The simple check items need triggers to raise a problem: on CA01, `CA01 HTTP 80 down`, High, `last(/CA01/net.tcp.service[http,,80])=0`; on DC01, `DC01 LDAP 389 down`, High, `last(/DC01/net.tcp.service[ldap,,389])=0`. CA01 drops ICMP at its own Windows Firewall, so unlink the ICMP Ping template from the CA01 host (host > Templates > Unlink and clear, never on the template itself).

## Part 9: Move the ops portal onto mon01 (last, once mon01 is stable)

The portal keeps its URL, certificate, basic auth and Proxmox token; only the box changes. ops01 stays powered off for a week as the fallback before it is destroyed. Reviewed on 2026-12-29 against what mon01 runs by then (Zabbix, Grafana, rsyslog): port 8000 is still unused there, and nothing in this part restarts those services.

**9.1 Check first** (bash, pve01; changes nothing):

```bash
pct exec 110 -- ls -l /etc/portal/portal.env /etc/portal/lab-ca-chain.pem /etc/caddy/certs/ops01.crt /etc/caddy/certs/ops01.key /etc/caddy/basic_auth.caddy /etc/systemd/system/portal.service /opt/portal/requirements.txt
pct exec 111 -- bash -c 'free -m; df -h /; ss -tlnp | grep ":8000 " || echo "port 8000 free"; for t in 172.20.20.10/636 172.20.20.11/80 172.20.10.10/8006 172.20.10.1/443; do timeout 5 bash -c "</dev/tcp/$t" && echo "$t ok" || echo "$t BLOCKED"; done'
```

Good: seven files listed, at least 400 MB in the `available` column (the portal is capped at 256 MB), `port 8000 free`, and four `ok` lines. DC01 on 636 is the one path mon01 has not used before.

**9.2 Copy the portal's files** (bash, pve01):

```bash
mkdir -p -m 700 /root/ops01-move
for f in /etc/portal/portal.env /etc/portal/lab-ca-chain.pem /etc/caddy/certs/ops01.crt /etc/caddy/certs/ops01.key /etc/caddy/basic_auth.caddy /etc/systemd/system/portal.service; do
  pct pull 110 "$f" "/root/ops01-move/$(basename "$f")"
done
pct exec 110 -- tar czf /root/portal-code.tgz --exclude=.venv -C /opt portal
pct pull 110 /root/portal-code.tgz /root/ops01-move/portal-code.tgz
pct exec 111 -- mkdir -p -m 700 /root/ops01-move
for f in /root/ops01-move/*; do pct push 111 "$f" "$f" --perms 600; done
pct exec 111 -- ls -l /root/ops01-move
rm -r /root/ops01-move
```

Good: seven files listed on mon01.

**9.3 Install it on mon01** (bash, mon01: `pct enter 111`). Same layout as ops01 (`portal/README.md`), with every owner and mode set explicitly:

```bash
cd /root/ops01-move
apt update && apt install -y python3-venv
useradd --system --home /opt/portal --shell /usr/sbin/nologin portal
tar xzf portal-code.tgz -C /opt --no-same-owner
python3 -m venv /opt/portal/.venv && /opt/portal/.venv/bin/pip install -r /opt/portal/requirements.txt
install -d -m 755 /etc/portal
install -o root -g portal -m 640 portal.env /etc/portal/portal.env
install -m 644 lab-ca-chain.pem /etc/portal/lab-ca-chain.pem
install -m 644 ops01.crt /etc/caddy/certs/ops01.crt
install -o root -g caddy -m 640 ops01.key /etc/caddy/certs/ops01.key
install -o root -g caddy -m 640 basic_auth.caddy /etc/caddy/basic_auth.caddy
install -m 644 portal.service /etc/systemd/system/portal.service
systemctl daemon-reload && systemctl enable --now portal
sleep 5; ss -tlnp | grep ":8000 "
runuser -u portal -- find /var/log/remote -type f -readable 2>/dev/null | head -1
```

Good: `127.0.0.1:8000`, never `*:8000`, and nothing after it. A file name on the last line would mean the portal's user can read the syslog copies [027]: stop and fix that first.

Then add the portal's block to Caddy (bash, mon01): append the `ops01.lab.rwglover.com:443` block from [`monitoring/mon01/Caddyfile`](../../monitoring/mon01/Caddyfile) to `/etc/caddy/Caddyfile`. Indent with spaces when pasting into a shell, because tabs trigger completion. Caddy restarts, so Zabbix and Grafana pages drop for a second:

```bash
cp /etc/caddy/Caddyfile /root/Caddyfile.before-portal
nano /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile && systemctl restart caddy
grep -c '^ops01.lab' /etc/caddy/Caddyfile
systemctl is-active caddy portal zabbix-server grafana-server rsyslog
```

Good: `Valid configuration`, `1`, and five times `active`. If Caddy fails, `cp /root/Caddyfile.before-portal /etc/caddy/Caddyfile && systemctl restart caddy` puts it back.

**9.4 Test it before anything points at it** (PowerShell, RWGCMD01). `--ssl-no-revoke` is there because RWGCMD01 can't resolve the CRL address:

```powershell
curl.exe --ssl-no-revoke -s -o NUL -w "%{http_code}\n" --resolve ops01.lab.rwglover.com:443:172.20.10.31 https://ops01.lab.rwglover.com/
```

Good: `401` (certificate accepted, login required). `000` with `SEC_E_INTERNAL_ERROR` means Caddy has no certificate for that name: the block is missing from its file. Then remove the copies (bash, mon01): `rm -r /root/ops01-move`.

**9.5 Switch the name** (fw01 web UI, Services > DNS Resolver > Host Overrides): edit `ops01` to IP `172.20.10.31`, Description `ops portal, now on mon01 (decision 025)`. Save, Apply Changes. Then on RWGCMD01 (PowerShell): `ipconfig /flushdns`. Open https://ops01.lab.rwglover.com, sign in, all checks green. To go back, set the IP to `172.20.10.30` again.

**9.6 Retire ops01** (bash, pve01): `pct set 110 --onboot 0 && pct shutdown 110`, then reload the portal page once more: it must still load with ops01 off. Zabbix may raise a problem for the stopped container 110; that one is expected. After a week with no problems: `pct destroy 110`. If you made fw01 rules or aliases for 172.20.10.30, delete them.

## Afterwards

- Add 111 to the nightly backup job when `backup1` exists [017].
- Part 9 was done on 2026-12-29, and the docs and dashboards were updated with it. Left: `pct destroy 110` about 2027-01-05, then drop ops01 from `CLAUDE.md`.
