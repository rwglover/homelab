# Plan: central syslog for fw01, DC01 and DC02

Roadmap item: Phase 3 "See", *send syslog from fw01 and the DCs to one place*. Decision 027. **Built 2026-12-23/24.** It depends on mon01, the Zabbix server from decision 025, live since 2026-12-22 ([runbook](../docs/runbooks/mon01-zabbix.md)).

Every step on fw01, DC01 and DC02 is done by T-Bone by hand. An agent never runs them (CLAUDE.md rule 1).

## Target

| Setting | Value |
|---|---|
| Collector | rsyslog on mon01 (LXC 111, Management LAN, 172.20.10.31), next to Zabbix. No new VM or container |
| Listeners | UDP 514 for fw01 (pfSense's built-in syslog sends UDP only). TCP 514 for DC01 and DC02 |
| Allowed senders | 172.20.10.1 (fw01), 172.20.20.10 (DC01), 172.31.20.4 (DC02). rsyslog refuses other sources at the input (`$AllowedSender`) and drops them again in the ruleset. UDP from the Management LAN can still be spoofed as fw01 |
| Storage | `/var/log/remote/<host>/YYYY-MM-DD.log`, group `zabbix`, mode 0640. Compressed after the day ends, deleted after 30 days |
| fw01 | Status > System Logs > Settings: remote logging to 172.20.10.31:514, source address LAN, RFC 5424 format |
| DC01, DC02 | Fluent Bit 5.2.2 as a LocalSystem service, its disk buffer capped at 256 MB. Sends chosen Security events and Critical/Error/Warning from System, Application, Directory Service, DNS Server and DFS Replication over TCP 514 |
| Alerts | Zabbix `logrt[]` items on mon01 read the files (Phase 6) |

Files in the repo:

- `monitoring/syslog/mon01/10-remote.conf`: rsyslog listener and per-host files
- `monitoring/syslog/mon01/remote-logs.cron`: compress and 30-day retention
- `monitoring/syslog/windows/fluent-bit.yaml`, `shape.lua`: DC configuration
- `scripts/Install-SyslogForwarder.ps1`: installs Fluent Bit on a DC (dry run by default)

## Why this shape

- **mon01, not a new box.** pve01 has no memory to spare. rsyslog needs a few MB, and Zabbix on the same host can alert on the files.
- **Plain files, not a log database.** Grep works, Zabbix log items work, and nothing new has to earn its RAM. Loki or Graylog can come later if Grafana needs log panels.
- **Fluent Bit on the DCs.** Windows has no built-in syslog sender. Windows Event Forwarding needs a Windows collector, and the only candidate is MGMT01, which isn't built. Fluent Bit is open source (Apache 2.0), runs as one service, and its release zip is pinned by SHA-256 like restic in [020].
- **Filtered Security events.** A DC writes thousands of logon successes (4624) a day. The forwarder sends the events a person should look at: failed logons, lockouts, account and group changes, audit policy changes and a cleared log. Full collection waits for Wazuh [019], which replaces Fluent Bit on the DCs.
- **Tiers (an exception to [019], accepted by T-Bone on 2026-12-23).** Syslog is push-only: the DCs open the connection, and mon01 gets no path into them. But whoever controls mon01 can delete or change the copies of Tier 0 audit events and silence the alerts on them. [019] makes Wazuh Tier 0 for that reason. This plan doesn't make mon01 Tier 0. Instead: the originals stay on each DC and are the record of truth, mon01 is administered only from RWGCMD01, which is treated as Tier 0 until MGMT01 exists [023], and nothing on mon01 can act on a DC. If that isn't enough, the alternative is to run mon01 as Tier 0.
- **Encryption.** DC02's logs cross the internet inside the WireGuard tunnel. DC01's and fw01's stay on lab VLANs in clear text. Syslog over TLS on 6514 with a CA01 certificate is a later step.

## Firewall changes on fw01

pfSense filters traffic where it enters fw01, so each sender needs a pass rule on its own interface, and nothing is needed on LAN. fw01's own syslog traffic starts on the firewall and needs no rule. gw01 already forwards VPC → wg0 (`cloud/gw01/nftables.conf`), so gw01 doesn't change.

| Item | Where | Name | Description |
|---|---|---|---|
| Host alias 172.20.10.31 | Firewall > Aliases > IP | `MON01`: already on fw01 from the SNMP work [026], so reuse it | `mon01 Zabbix monitoring server 172.20.10.31` |
| Pass rule: TCP, source 172.20.20.10, destination `MON01` port 514 | Firewall > Rules > SERVERS, above any block rules | `DC01 syslog to mon01` | `DC01 -> mon01 TCP 514 syslog [027]` |
| Pass rule: TCP, source alias `DC02`, destination `MON01` port 514 | Firewall > Rules > VULTR (tun_wg1), above any block rules | `DC02 syslog to mon01` | `DC02 -> mon01 TCP 514 syslog via tunnel [027]` |

pfSense rules have only a Description field. Type the Description text there, and the Name is the label used in these docs.

## Phases

One phase at a time. Each ends with a check that has to pass before the next one starts.

### Phase 0: Ready
Done (2026-12-22): mon01 is live with Zabbix agent 2, so the `zabbix` group exists [025]. fw01 has the `MON01` [026] and `DC02` [018] aliases.

### Phase 1: Receiver on mon01 (bash on mon01, about 10 min)
1. `apt install -y rsyslog` (the Debian LXC template logs to journald only).
2. Copy `10-remote.conf` to `/etc/rsyslog.d/` and `remote-logs.cron` to `/etc/cron.d/remote-logs`.
3. `install -d -o root -g zabbix -m 0750 /var/log/remote`. If the `zabbix` group doesn't exist, the Zabbix agent isn't installed yet: install it first.
4. `rsyslogd -N1`, then `systemctl restart rsyslog`.

Done when: `ss -lntu | grep ':514 '` shows UDP and TCP listeners.

### Phase 2: fw01 (pfSense web UI, about 5 min)
Status > System Logs > Settings:
1. General Logging Options: Log Message Format = `syslog (RFC 5424, with RFC 3339 microsecond-precision timestamps)`.
2. Remote Logging Options: check Enable Remote Logging. Source Address = `LAN`. IP Protocol = `IPv4`. Remote log servers = `172.20.10.31:514`. Remote Syslog Contents = `Everything`.
3. Save.

Done when: sign out and back in to the web UI, and on mon01 `tail /var/log/remote/fw01/$(date +%F).log` shows the login.

### Phase 3: fw01 rules for the DCs (pfSense web UI, about 5 min)
Add the alias and the two rules in the table above, then Apply Changes.

Done when: on DC01, PowerShell `Test-NetConnection 172.20.10.31 -Port 514` returns `TcpTestSucceeded : True`.

### Phase 4: DC01 (PowerShell on DC01 over SSH, from MGMT01 since [033], about 15 min)
1. Read-only check that the events will exist: `auditpol /get /category:"Logon/Logoff","Account Logon","Account Management","Policy Change"`. Logon, Kerberos Authentication Service, User Account Management and Security Group Management need Failure (and Success for the account ones).
2. On RWGCMD01 (PowerShell): download `fluent-bit-5.2.2-win64.zip` from the official Fluent Bit Windows download page, and check that `Get-FileHash` matches both that page and the hash pinned in the script. Put the zip, `scripts\Install-SyslogForwarder.ps1`, `fluent-bit.yaml` and `shape.lua` in one local folder named `syslog`, then `scp -r syslog dc01:C:/Tools/` so they land in `C:\Tools\syslog`. (Since 2026-12-31 fw01 rejects that copy from RWGCMD01. The files have to go through MGMT01 [033].) The DCs download nothing.
3. On DC01, lock the folder so only admins can change the files before install: `icacls C:\Tools\syslog /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F'`
4. On DC01: `C:\Tools\syslog\Install-SyslogForwarder.ps1` (dry run), then add `-Commit`.
5. Test events:
   - `eventcreate /T WARNING /ID 999 /L APPLICATION /SO RWG-SyslogTest /D "syslog test"`
   - `net use \\DC01\IPC$ /user:syslog-test@ad.rwglover.com NotThePassword1` (fails on purpose: event 4625)

Done when: on mon01, `grep -E 'EventID=(999|4625)' /var/log/remote/dc01/$(date +%F).log` shows both.

### Phase 5: DC02 (PowerShell on DC02's console, about 10 min)
The Vultr console can't paste, so the files come from DC01 over SMB, which the AD rules already allow:
1. `New-Item -ItemType Directory -Force C:\Tools`, then `Copy-Item \\DC01\C$\Tools\syslog C:\Tools\syslog -Recurse`
2. The same `icacls` line as on DC01.
3. `C:\Tools\syslog\Install-SyslogForwarder.ps1`, then again with `-Commit`.
4. The same two test events, with `\\DC02\IPC$`.

Done when: the same grep finds both in `/var/log/remote/dc02/`.

### Phase 6: Alerts in Zabbix (Zabbix web UI)
Built 2026-12-24 as three log items on the mon01 host (Zabbix agent (active), type Log, 30s), each with a `count(<item>,10m)>0` trigger that clears on its own. Zabbix allows a regular expression in the file name only, so each DC gets its own item. The patterns are anchored to the start of the message (after the timestamp, host and tag), so a user name such as `EventID=1102` inside an event can't fake an alert. mon01's default Linux template already alerts on a filling disk.

| Item | Key | Trigger | Severity |
|---|---|---|---|
| `DC01 security alert events` | `logrt["/var/log/remote/dc01/^[0-9-]+\.log$","^\S+ \S+ \S+ EventID=(1102\|4719\|4740\|4794) "]` | `DC01 lockout, audit log cleared or audit/DSRM change` | High |
| `DC02 security alert events` | same, `dc02` | `DC02 lockout, audit log cleared or audit/DSRM change` | High |
| `fw01 web login failures` | `logrt["/var/log/remote/fw01/^[0-9-]+\.log$","webConfigurator authentication error"]` | `fw01 failed web login` | Warning |

The first plan had separate lockout and audit items; they were merged to keep the list short.

Done (2026-12-24): a wrong-password sign-in to fw01 raised `fw01 failed web login`. Still to test: a lockout on a throwaway account raises the DC trigger (then delete the account).

## Rollback

- DCs: `Stop-Service fluent-bit; sc.exe delete fluent-bit`, then delete `C:\Program Files\fluent-bit` and `C:\ProgramData\fluent-bit`.
- fw01: uncheck Enable Remote Logging; disable the two rules.
- mon01: delete `/etc/rsyslog.d/10-remote.conf` and `/etc/cron.d/remote-logs`, restart rsyslog.

## Sizing

fw01 with firewall events is the loudest sender. Expect well under 200 MB a day before compression and a tenth of that after, so 30 days fits in about 2 GB of mon01's 24 GB disk. The Phase 6 disk trigger catches a surprise.

## Verified in a sandbox (2026-12-21)

- `rsyslogd -N1` accepts `10-remote.conf` (rsyslog 8.2312). With the fw01 address swapped for 127.0.0.1, a UDP RFC 5424 message and a TCP octet-counted message landed in `remote/fw01/<date>.log`, the directory 0750 and the file 0640, group `zabbix`.
- `shape.lua` flattens a multi-line event to one line, strips spaces from the channel name ("Directory Service" to `DirectoryService`) and maps Windows Level 2 to syslog severity 3.
- `fluent-bit.yaml` parses as YAML. `syslog_framing` needs Fluent Bit 5.2.0 or later.
- With the 127.0.0.1 swap, a TCP connection from a source not in `$AllowedSender` is refused ("disallowed sender ... discarded").
- `Install-SyslogForwarder.ps1` parses in PowerShell 7. It has not run on Windows yet, and Fluent Bit's real output hasn't been fed to rsyslog yet: Phase 4 is the first end-to-end test.
- The pinned SHA-256 was read from the Fluent Bit download page on 2026-12-21, not computed from the zip: Phase 4 step 2 checks it.
