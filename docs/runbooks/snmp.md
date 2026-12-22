# Runbook: SNMP on fw01, pve01 and the switch

Roadmap Phase 3 ("See"). Decision [026](../decisions.md).

**Done when:** Zabbix on mon01 polls fw01 over SNMPv3 (authPriv, read-only) and shows traffic for each fw01 interface (LAN, VLANs, WAN, WireGuard tunnels).

**Already done by mon01 [025]:** pve01 is monitored through the Proxmox API (read-only token), and the switch (`sw01-gs308e`) by ping. The `fw01` host exists in Zabbix with an SNMP interface on 172.20.10.1 and the ICMP Ping template.

| Part | What | Where | Time |
|---|---|---|---|
| 1 | Make the SNMP user's two passwords | Password manager on RWGCMD01 | 5 min |
| 2 | SNMPv3 on fw01 | fw01 web UI | 15 min |
| 3 | Test from mon01, then switch on the fw01 template | bash on mon01, then the Zabbix web UI | 15 min |
| 4 | Optional: SNMPv3 on pve01 | bash on pve01 | 15 min |

Do one part at a time. Each part ends with a check.

## The design in one table

| Device | Agent | Version | Listens on | Who may ask |
|---|---|---|---|---|
| fw01 | NET-SNMP package (not the built-in `bsnmpd`, which has no v3) | v3 authPriv only | LAN (172.20.10.1) UDP 161 | mon01 only (fw01 rule) |
| pve01 (optional, Part 4) | Debian `snmpd` | v3 authPriv only | 172.20.10.10 UDP 161 | Same subnet as mon01; Proxmox firewall rule if it's on |
| Switch (Netgear GS308E) | None. A "Plus" switch has no SNMP agent | n/a | n/a | Ping only (done in [025]) |

- One SNMPv3 user, `monitor`, read-only, on both devices. Auth SHA, privacy AES (128). Both passwords at least 12 characters, different from each other, kept in the password manager. **Never commit them.**
- No v1 or v2c community anywhere. The built-in pfSense SNMP service (Services > SNMP) stays **off**.
- SNMP traps are out of scope. Syslog covers events (separate runbook).
- Bandwidth per VLAN comes from fw01's interfaces (`ifHCInOctets` / `ifHCOutOctets` on LAN, each VLAN, WAN, `tun_wg0` and `tun_wg1`). The switch can't give per-port counters.

---

## Part 1: Make the passwords (5 min)

In the password manager on RWGCMD01, make one entry:

- Title: `SNMPv3 monitor (fw01, pve01)`
- User: `monitor`
- Auth password: 20 random characters, letters and digits only (no quotes, `$` or spaces, so it pastes safely into bash and the pfSense form)
- Privacy password: a different 20 random characters, same rule

**Check:** the entry exists and the two passwords differ.

---

## Part 2: SNMPv3 on fw01 (15 min)

All in the fw01 web UI, `https://172.20.10.1`.

**2.1 Install the package.** System > Package Manager > Available Packages, search `net-snmp`, Install, Confirm. Wait for "Success".

**2.2 Make sure the built-in service is off.** Services > SNMP: **Enable** unticked. Save if you changed it. Two agents can't both own UDP 161.

**2.3 Configure NET-SNMP.** Services > NET-SNMP.

- General tab: **Enable** ticked. Leave other defaults. Save.
- Host Information tab: System Location `Lab rack`, System Contact `lab admin`. Save. (No real address or email, rule 4.)
- Users tab: Add.
  - Username: `monitor`
  - Type: Read-only
  - Auth type: SHA, Password: the auth password from Part 1
  - Privacy protocol: AES, Password: the privacy password
  - Minimum security level: Privacy (authPriv)
  - Save.
- Communities tab: leave **empty**. Delete any entry that is there.
- Agent / Server tab: bind to **LAN** only, protocol UDP, port 161. Save.

The tab and field names above come from the package's documentation and forum posts, not from this fw01. If a field is named differently, stop and check before guessing.

**2.4 Firewall rule.** Firewall > Aliases. If `MON01` is already there (from the mon01 build), use it. If not, Add:

- Name: `MON01`
- Description: `mon01 Zabbix monitoring server 172.20.10.31`
- Type: Host(s), IP: `172.20.10.31`

Then Firewall > Rules > LAN > Add (top):

- Action Pass, Interface LAN, Protocol UDP
- Source: Address or Alias `MON01`
- Destination: This Firewall (self), port 161
- Description: `mon01 SNMP poll to fw01 (decision 026)`

If the LAN tab still has the default "allow LAN to any" rule, this rule changes nothing today. It is there so SNMP keeps working when that rule is narrowed in Phase 4.

**2.5 Check.** Status > Services: `netsnmpd` shows running. Diagnostics > Sockets: something is listening on `172.20.10.1:161` UDP, and not on the WAN address.

---

## Part 3: Test from mon01, then switch on the fw01 template (15 min)

**3.1 Test** in **bash on mon01** (`apt install -y snmp` first if `snmpget` is missing). The passwords go in a file only you can read, not on the command line:

```bash
umask 077; mkdir -p ~/.snmp
read -rsp 'Auth password: ' A; echo
read -rsp 'Privacy password: ' X; echo
cat > ~/.snmp/snmp.conf <<EOF
defVersion 3
defSecurityName monitor
defSecurityLevel authPriv
defAuthType SHA
defAuthPassphrase $A
defPrivType AES
defPrivPassphrase $X
EOF
unset A X
# Numeric OIDs, because Debian doesn't load MIB names by default
# 1.3.6.1.2.1.1.5.0 = sysName, 1.3.6.1.2.1.1.3.0 = sysUpTime, 1.3.6.1.2.1.31.1.1.1.1 = ifName
snmpget 172.20.10.1 1.3.6.1.2.1.1.5.0 1.3.6.1.2.1.1.3.0
snmpwalk 172.20.10.1 1.3.6.1.2.1.31.1.1.1.1
```

Expected: fw01's name and uptime, then its interface list. Note the interface names for the dashboards.

**Negative test:** a v2c query must fail (time out after a few seconds):

```bash
snmpget -v2c -c public 172.20.10.1 1.3.6.1.2.1.1.5.0
```

Then delete the file, so the passwords live only in Zabbix and the password manager: `rm ~/.snmp/snmp.conf`

**3.2 Switch on the template** in the Zabbix web UI (`https://mon01.lab.rwglover.com`): Data collection > Hosts > `fw01`.

- Interfaces > SNMP (172.20.10.1, port 161): SNMP version SNMPv3, Security name `monitor`, Security level authPriv, Authentication protocol SHA1, Privacy protocol AES128, and the two passwords. Leave Context name empty.
- Templates: add `PFSense by SNMP`. Keep ICMP Ping.
- Update.

**Check:** after about 5 minutes the host's availability icon turns green (SNMP), and Monitoring > Latest data for fw01 shows interface traffic. Send the interface names to the Grafana dashboards work.

If `PFSense by SNMP` isn't in the template list, search Templates for `pfsense` and stop to check before picking another.

---

## Part 4 (optional): SNMPv3 on pve01 (15 min)

Skipped on 2026-12-22 (decision 026). Kept here in case you later want per-interface counters for pve01 (`vmbr0`, VM taps). The Proxmox API template already gives CPU, memory, storage and VM status. If you do it, add `Linux by SNMP` and an SNMPv3 interface on 172.20.10.10 to the `pve01` host in Zabbix, with the same settings as 3.2.


All commands run in **bash on pve01** as root (web UI > pve01 > Shell, or SSH).

**4.1 Install, then stop it** so we can add the user:

```bash
apt update && apt install -y snmpd snmp
systemctl stop snmpd
```

**4.2 Replace the config** with a v3-only one bound to the Management LAN address:

```bash
cp /etc/snmp/snmpd.conf /etc/snmp/snmpd.conf.dist
cat > /etc/snmp/snmpd.conf <<'EOF'
# Managed by hand. See docs/runbooks/snmp.md in the homelab repo.
agentAddress udp:172.20.10.10:161
sysLocation Lab rack
sysContact lab admin
# SNMPv3 only: one read-only user, encryption required
rouser -s usm monitor priv
# Disk usage for every mounted filesystem, warn under 10% free
includeAllDisks 10%
EOF
```

**4.3 Add the user** without the passwords landing in bash history. Paste each password when asked (nothing shows as you type):

```bash
read -rsp 'Auth password: ' A; echo
read -rsp 'Privacy password: ' X; echo
echo "createUser monitor SHA \"$A\" AES \"$X\"" >> /var/lib/snmp/snmpd.conf
unset A X
chown Debian-snmp:Debian-snmp /var/lib/snmp/snmpd.conf
chmod 600 /var/lib/snmp/snmpd.conf
systemctl enable --now snmpd
```

When `snmpd` starts it turns the `createUser` line into a hashed `usmUser` line and removes the plain text.

**4.4 Check:**

```bash
ss -ulnp | grep 161
grep -c createUser /var/lib/snmp/snmpd.conf
```

Expected: `snmpd` listening on `172.20.10.10:161` only, and `0` (the plain-text line is gone).

**4.5 Proxmox firewall.** Datacenter > Firewall > Options. If **Firewall** is `No`, skip this. If it is `Yes`, add at pve01 > Firewall > Add: Direction in, Action ACCEPT, Protocol udp, Source `172.20.10.31`, Dest. port 161, Comment `mon01 SNMP poll (decision 026)`.

---

## The switch: nothing to do

The Netgear GS308E is a "Plus" switch. It has a web UI and no SNMP agent, so there is nothing to turn on.

- It is already in Zabbix as `sw01-gs308e` with ICMP Ping [025].
- Its traffic still shows up: fw01's LAN and VLAN interfaces carry everything that crosses the trunk, and pve01's `vmbr0` carries the hypervisor's share.

If per-port switch stats ever matter, the fix is a switch with SNMP (for example Netgear's GS308T "Smart" line), which would need its own decision.

## Rollback

- fw01: Services > NET-SNMP > untick Enable, then delete the `mon01 SNMP poll to fw01 (decision 026)` rule. Uninstall the package if you like.
- pve01: `systemctl disable --now snmpd` (bash, pve01).
