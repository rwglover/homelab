# CLAUDE.md

Instructions for Claude (and any other agent) working in this repository. Read this before you change anything.

## What this repo is

Documentation, scripts and small tools for a home lab that runs a small enterprise in miniature: pfSense, VLANs, Active Directory, a two-tier PKI and tiered administration. It is also a public portfolio, so everything here must be safe to publish.

- `docs/` architecture, network diagram and numbered decisions. `docs/decisions.md` is the record of why things are the way they are.
- `scripts/` PowerShell for building the Windows side.
- `portal/` the lab ops portal (FastAPI + HTMX). See `portal/README.md`.
- `console/` the rack touchscreen console for a Raspberry Pi 5 (console01, 172.20.10.32, planned, decision 034). See `console/README.md`.

## The lab, as it actually is

Check `docs/network-diagram.md` if anything here looks out of date, and update both together.

| Network | Subnet | What lives there |
|---|---|---|
| Management LAN (untagged) | 172.20.10.0/24, gateway 172.20.10.1 | fw01 web UI (172.20.10.1), pve01 (172.20.10.10), RWGCMD01 workstation (ThinkPad, not domain-joined, 172.20.10.20), mon01 Zabbix 8.0, syslog, Grafana and the ops portal (172.20.10.31, LXC 111, live since 2026-12-22, decisions 025, 027, 031). ops01 (172.20.10.30, LXC 110) is powered off since 2026-12-29 and only a fallback until it is destroyed about 2027-01-05; the name `ops01.lab.rwglover.com` points at mon01 |
| VLAN 20 SERVERS | 172.20.20.0/24 | DC01 172.20.20.10, CA01 172.20.20.11, ROOTCA01 (powered off), MGMT01 172.20.20.12 (Tier 0 admin VM, VM 104, SSH from pve01 only, decisions 024, 033), Wazuh (planned) |
| VLAN 30 CLIENTS | 172.20.30.0/24 | Domain workstations (none right now) |
| VLAN 40 DMZ | 172.20.40.0/24 | change-dev01 beta change portal 172.20.40.10 (planned, decision 022), WEB-01 + Keycloak (planned, not built) |
| WireGuard | 172.20.99.0/24 | Remote admin peers |
| Cloud tunnel | 172.20.98.0/24 | fw01 tun_wg1 (.1) to gw01 on Vultr (.2), started outbound from fw01, up since 2026-12-19 (decisions 018, 020) |
| Reserved | 172.31.0.0/16 | Cloud. Vultr lab-vpc = 172.31.20.0/24 (gw01's private side .3; DC02 .4 with no public interface; decisions 018, 020) |

- For VLANs, the third octet matches the VLAN ID. Inter-VLAN traffic is denied by default and opened one flow at a time.
- Names: AD domain `ad.rwglover.com` (DC01 is DNS for it). Firewall and hypervisor live outside AD on purpose: `fw01.lab.rwglover.com`, `pve01.lab.rwglover.com`.
- PKI: offline root "RWG Root CA" on ROOTCA01, issuing CA "RWG Issuing CA 01" on CA01. CRLs and AIA are served by IIS on CA01 at `http://pki.ad.rwglover.com/CertEnroll/` (folder `C:\PKI`). Issuing CA: base CRL weekly, delta CRL daily. **Republish the root CRL before 29 May 2027** (its nextUpdate, the hard expiry, is 1 June 2027).
- `pki.ad.rwglover.com` does not resolve from the Management LAN today. Tools there use `http://172.20.20.11/CertEnroll/`.
- One hypervisor (pve01, Proxmox VE 9, 24 GB RAM, moving to 32 GB). Every VM or container has to earn its memory.
- The lab sits behind a residential router nobody here administers. There is no inbound access from the internet.
- Keycloak does not exist yet. Don't write code that assumes it does.
- gw01 exists (Debian 12 on Vultr, decision 018) and is Tier 0. DC02 exists (172.31.20.4, AD site VULTR, replicating since 2026-12-20). Wazuh does not exist yet (decision 019). Rule 1 applies to gw01 and DC02.
- Tier 0 servers are administered from MGMT01 only. fw01 rejects SSH, RDP and WinRM from RWGCMD01 to DC01, CA01, MGMT01, DC02 and gw01 (decision 033), so don't write steps that need them.
- fw01 sends upstream DNS to Cloudflare over DNS over TLS, because the upstream router rewrites plain DNS (decision 021). If lab DNS breaks, check that first.

## Rules for agents

1. **Never change DC01, CA01, ROOTCA01, MGMT01, gw01 or DC02.** They are Tier 0. Read-only checks (HTTP CRL downloads, TLS handshakes) are fine.
2. **Read-only credentials only.** The portal uses a Proxmox API token with the PVEAuditor role. Never ask for, store or use domain admin, root SSH keys or tokens with write rights.
3. **No secrets in Git.** Real values live in `.env` / `/etc/portal/portal.env` on the host. Commit only `*.example` files. Treat this repo as public.
4. **No real personal details** (home address, upstream router details, account emails) in committed files.
5. **Don't open new firewall paths into Management or SERVERS from the DMZ.** The DMZ may reach DC01 on TCP 636 only (decision 009).
6. Every design change gets a short entry in `docs/decisions.md` (Date, Context, Decision, Why, Verified).
7. Commands for the human: say which shell they run in (PowerShell on Windows, bash on pve01 or Linux). Quote certutil verbs that contain dots in PowerShell, for example `certutil "-ca.chain"`.

## Working on the portal

```bash
cd portal
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest            # unit tests, no lab access needed
ruff check .      # lint
```

Before a change to `portal/` is merged, run the `qa-sec-auditor` subagent (`.claude/agents/qa-sec-auditor.md`) and fix what it finds.
