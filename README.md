# Homelab: a small enterprise on one Proxmox host

A self-hosted lab built to practise systems administration the way it's done at work: a segmented network behind its own firewall, Active Directory with tiered administration, a two-tier PKI with autoenrollment and LDAPS, VPN remote access, and a read-only ops portal that watches for what's about to expire. A second domain controller runs off-site in the cloud, reached by a tunnel the lab starts itself, with encrypted nightly AD backups beside it. Every significant choice is written down in [docs/decisions.md](docs/decisions.md), and the automation lives in this repo.

**Start here:** [Architecture](docs/architecture.md) · [Network diagram](docs/network-diagram.md) · [Decision log](docs/decisions.md)

## At a glance

```mermaid
flowchart LR
    up["Upstream network"] --> fw["pfSense firewall<br/>VLANs + WireGuard"]
    fw --> mg["Management<br/>Proxmox, workstation,<br/>ops portal, monitoring"]
    fw --> sv["Servers<br/>AD DS, AD CS"]
    fw --> cl["Clients<br/>domain workstations"]
    fw --> dz["DMZ<br/>web + SSO (planned)"]
    fw -. "outbound WireGuard" .-> cloud["Vultr<br/>gw01 + DC02"]
```

## What's built

| Area | What it shows |
|---|---|
| **Network** | pfSense CE with 802.1Q VLANs for management, servers, clients and DMZ. Inter-VLAN traffic denied by default and opened per flow. |
| **Active Directory** | Windows Server 2025 Core domain controller managed over SSH and PowerShell. Scripted OU structure, redirected default containers, delegated domain join with `MachineAccountQuota = 0`. |
| **Tiered admin** | Separate Tier 0, 1 and 2 admin accounts per person, Tier 0 in Protected Users, no RSAT on workstations. |
| **PKI** | Offline root CA and an enterprise issuing CA. Kerberos, Workstation and Web Server templates. GPO-driven autoenrollment. HTTP CRL/AIA. LDAPS verified with TLS 1.3. The pfSense and Proxmox web UIs use CA01-issued certificates instead of self-signed ones. |
| **Remote access** | WireGuard on pfSense with per-device peers and dynamic DNS. Tailscale on the management workstation for off-site Remote Desktop, since the upstream router can't forward ports. |
| **DNS** | fw01 forwards upstream queries over DNS over TLS, because the upstream router intercepts and rewrites plain DNS [021]. |
| **Cloud site** | Site-to-site WireGuard that fw01 starts outbound to gw01 on Vultr, with gw01's nftables ruleset kept in this repo. DC02 replicates with DC01 from its own AD site and has no public interface [018]. |
| **Off-site backups** | DC01's system state [020], the issuing CA's database and key [029], and the management workstation with mirrors of the GitHub repos [028] go daily, encrypted with restic, to an append-only store on gw01. Each machine has its own login and password, and each job reports its result to the monitoring server [030]. |
| **Monitoring** | Zabbix 8.0 LTS on mon01 with read-only credentials [025]: SNMPv3 from the firewall [026], central syslog from the firewall and both domain controllers [027], and Grafana dashboards for uptime, bandwidth and disk [031]. |
| **Endpoint** | The first domain-joined Windows 11 client left the domain to become the management workstation [014], so a domain test client VM will confirm workstation autoenrollment. |
| **Management workstation** | RWGCMD01, a standalone ThinkPad on the Management LAN: wired only, trusts the lab PKI by importing the CA chain, key-based SSH, no domain passwords cached. Its SSH key is gone from the Tier 0 servers, and fw01 rejects direct logons from it [014, 023, 032, 033]. |
| **Ops portal** | [`portal/`](portal/README.md): FastAPI + HTMX page showing CRL and certificate expiry and Proxmox health, with read-only credentials only. Tested in CI and running on mon01 [016, 025]. |
| **Rack console** | [`console/`](console/README.md): a Raspberry Pi touchscreen that draws the lab as a live metro map, with read-only access. Built and tested with sample data, not installed yet [034]. |

## Hardware

| Role | Device | Notes |
|---|---|---|
| Firewall | Mini PC, 2 NICs | pfSense CE |
| Hypervisor | HISTTON mini PC, i5-10310U, 24 GB RAM (32 GB planned), ~465 GB SSD | Proxmox VE 9.2 |
| Backup disks | 4 × 1 TB 2.5" SATA | Waiting on a dock or NAS; one for vzdump, one rotated offline |
| Switch | Netgear GS308E | 802.1Q VLANs |

## Hosts

| Host | Role | OS | Zone |
|---|---|---|---|
| fw01 | Firewall, router, DNS resolver, VPN | pfSense CE | Edge |
| pve01 | Hypervisor | Proxmox VE 9 | Management |
| DC01 | Domain controller, DNS | Windows Server 2025 Core | Servers |
| CA01 | Enterprise issuing CA | Windows Server 2025 | Servers |
| ROOTCA01 | Offline root CA (powered off) | Windows Server 2025 | Servers |
| RWGCMD01 | Management workstation and automation host (Lenovo ThinkPad, 16 GB, not domain-joined) | Windows 11 Pro | Management, 172.20.10.20 |
| mon01 | Monitoring: Zabbix 8.0 LTS, Grafana and the ops portal (LXC) | Debian 13, PostgreSQL, Caddy | Management, 172.20.10.31 |
| MGMT01 | Tier 0 management VM, reached only through pve01 [024, 033] | Windows Server 2025 | Servers, 172.20.20.12 |
| WEB-01 | Web server and SSO *(planned)* | Debian, nginx, Keycloak | DMZ |
| Wazuh | Security monitoring *(planned)* | Ubuntu 24.04 | Servers |
| gw01 | Cloud WireGuard gateway and backup target | Debian 12 on Vultr | Cloud, tunnel 172.20.98.2 |
| DC02 | Second domain controller, off-site | Windows Server 2025 Core on Vultr | Cloud VPC, no public IP |

## Repository layout

```
docs/
  architecture.md      how it fits together and why
  network-diagram.md   topology, address plan, traffic policy
  decisions.md         numbered decision log
  runbooks/            step-by-step procedures (backups, monitoring, SNMP, Grafana)
plans/                 build plans for larger pieces of work
monitoring/            Zabbix template, Grafana dashboards, Caddy and syslog config
scripts/               PowerShell used to build and run the lab
cloud/gw01/            Vultr gateway config: WireGuard, nftables, append-only restic server
console/               rack touchscreen console (Python, no framework), tests and Pi setup files
portal/                lab ops portal (FastAPI + HTMX), tests and deploy files
CLAUDE.md              rules for AI agents working in this repo
.claude/agents/        read-only security and quality reviewer
.github/workflows/     CI: portal tests and lint
```

## Roadmap

- [x] Network, VLANs and default-deny firewall policy
- [x] AD forest, OU design, delegated domain join
- [x] Two-tier PKI, autoenrollment, LDAPS
- [x] WireGuard (in-house)
- [x] Domain-joined Windows 11 client
- [x] CA-issued certificates on the firewall and hypervisor web UIs
- [x] Ops portal with CI, running on mon01 [016, 025]
- [x] fw01 upstream DNS over TLS [021]
- [x] gw01 on Vultr and the outbound site-to-site tunnel [018]
- [ ] Scheduled backups with a tested restore ([runbook](docs/runbooks/proxmox-backup.md), decision 017)
- [x] Off-site DC02 on Vultr, replicating with DC01 [018]
- [x] Nightly off-site AD backups to gw01 [020]
- [x] Restore test of the off-site backup and a DC01-down failover test [018, 020]
- [x] Off-site backup of the issuing CA, the workstation and the GitHub repos [028, 029]
- [x] Monitoring server with SNMP, central syslog and Grafana dashboards [025, 026, 027, 031]
- [ ] More alerts: DC health, WireGuard handshakes
- [ ] Security monitoring: Wazuh with a tier-aware containment responder [019]
- [x] Tier 0 management VM, and direct Tier 0 logons from the workstation blocked [024, 033]
- [ ] Tier logon restrictions
- [ ] DMZ web server with Keycloak SSO federated to AD over LDAPS
- [ ] Off-site WireGuard for admin devices
- [ ] VM templates, Terraform (Proxmox provider) and Ansible
- [ ] CI for scripts: Pester and PSScriptAnalyzer in GitHub Actions
- [ ] Hybrid identity with Microsoft Entra ID

## What I'd point out in an interview

- **Least privilege by design, not by policy document.** Tier separation, a non-domain-joined automation host, delegated join rights and a DMZ that can reach exactly one port on the DC.
- **PKI done properly.** The root is offline, revocation is reachable over HTTP, and its one hard deadline (root CRL republish before May 2027) is tracked and will be monitored.
- **Working under real constraints.** The lab sits behind a router I don't control, so remote access, DNS and the public website were designed around that, with a fallback written down. The cloud DC follows the same rule: the lab dials out to it, so it needs no inbound connection from the internet.
- **Tools that can't break what they watch.** The ops portal reads with a PVEAuditor token, plain-HTTP CRL downloads and TLS handshakes. It was moved out of a proposed DMZ placement because an admin page has no business there [016].
- **A replica isn't a backup.** DC02 comes with separate off-site system-state backups, and it is never restored from a cloud snapshot, which would cause a USN rollback.
- **Decisions are written down.** Each significant choice has a numbered entry saying what was decided and why.

## Security note

No passwords, keys, public IP addresses or firewall exports are stored in this repository. Internal addresses are RFC 1918 and not reachable from the internet.
