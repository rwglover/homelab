# Homelab: a small enterprise on one Proxmox host

A self-hosted lab built to practise systems administration the way it's done at work: a segmented network behind its own firewall, Active Directory with tiered administration, a two-tier PKI with autoenrollment and LDAPS, and VPN remote access. Every significant choice is written down in [docs/decisions.md](docs/decisions.md), and the automation lives in this repo.

**Start here:** [Architecture](docs/architecture.md) · [Network diagram](docs/network-diagram.md) · [Decision log](docs/decisions.md)

## At a glance

```mermaid
flowchart LR
    up["Upstream network"] --> fw["pfSense firewall<br/>VLANs + WireGuard"]
    fw --> mg["Management<br/>Proxmox, jump host"]
    fw --> sv["Servers<br/>AD DS, AD CS"]
    fw --> cl["Clients<br/>Windows 11"]
    fw --> dz["DMZ<br/>web + SSO (planned)"]
```

## What's built

| Area | What it shows |
|---|---|
| **Network** | pfSense CE with 802.1Q VLANs for management, servers, clients and DMZ. Inter-VLAN traffic denied by default and opened per flow. |
| **Active Directory** | Windows Server 2025 Core domain controller managed over SSH and PowerShell. Scripted OU structure, redirected default containers, delegated domain join with `MachineAccountQuota = 0`. |
| **Tiered admin** | Separate Tier 0, 1 and 2 admin accounts per person, Tier 0 in Protected Users, no RSAT on workstations. |
| **PKI** | Offline root CA and an enterprise issuing CA. Kerberos, Workstation and Web Server templates. GPO-driven autoenrollment. HTTP CRL/AIA. LDAPS verified with TLS 1.3. |
| **Remote access** | WireGuard on pfSense with per-device peers and dynamic DNS. Tailscale on the management workstation for off-site Remote Desktop, since the upstream router can't forward ports. |
| **Endpoint** | Domain-joined Windows 11 client that autoenrolled its machine certificate. |
| **Automation host** | Non-domain-joined jump host with key-based SSH into scoped accounts, no Tier 0 credentials. |

## Hardware

| Role | Device | Notes |
|---|---|---|
| Firewall | Mini PC, 2 NICs | pfSense CE |
| Hypervisor | HISTTON mini PC, i5-10310U, 24 GB RAM, 250 GB SSD | Proxmox VE 9.2 |
| Switch | Netgear GS308E | 802.1Q VLANs |

## Hosts

| Host | Role | OS | Zone |
|---|---|---|---|
| fw01 | Firewall, router, DNS resolver, VPN | pfSense CE | Edge |
| pve01 | Hypervisor | Proxmox VE 9 | Management |
| DC01 | Domain controller, DNS | Windows Server 2025 Core | Servers |
| CA01 | Enterprise issuing CA | Windows Server 2025 | Servers |
| ROOTCA01 | Offline root CA (powered off) | Windows Server 2025 | Servers |
| RWGCMD01 | Management workstation (formerly WIN11-CLIENT) | Windows 11 Enterprise | Clients, moving to Management |
| AGENT01 | Automation jump host *(being rebuilt as a VM)* | TBD | Management |
| MGMT01 | Tier 0 management VM *(planned)* | Windows Server 2025 | Servers |
| WEB-01 | Web server and SSO *(planned)* | Debian, nginx, Keycloak | DMZ |

## Repository layout

```
docs/
  architecture.md      how it fits together and why
  network-diagram.md   topology, address plan, traffic policy
  decisions.md         numbered decision log
scripts/               PowerShell used to build and run the lab
```

## Roadmap

- [x] Network, VLANs and default-deny firewall policy
- [x] AD forest, OU design, delegated domain join
- [x] Two-tier PKI, autoenrollment, LDAPS
- [x] WireGuard (in-house)
- [x] Domain-joined Windows 11 client
- [ ] Tier logon restrictions and a Tier 0 management VM
- [ ] Off-site WireGuard
- [ ] Scheduled backups with a tested restore
- [ ] DMZ web server with Keycloak SSO federated to AD over LDAPS
- [ ] VM templates, Terraform (Proxmox provider) and Ansible
- [ ] Monitoring and alerting (DC health, certificate and CRL expiry, VPN)
- [ ] CI for scripts: Pester and PSScriptAnalyzer in GitHub Actions
- [ ] Hybrid identity with Microsoft Entra ID
- [ ] Site-to-site VPN to AWS and a second domain controller there

## What I'd point out in an interview

- **Least privilege by design, not by policy document.** Tier separation, a non-domain-joined automation host, delegated join rights and a DMZ that can reach exactly one port on the DC.
- **PKI done properly.** The root is offline, revocation is reachable over HTTP, and its one hard deadline (root CRL republish before May 2027) is tracked and will be monitored.
- **Working under real constraints.** The lab sits behind a router I don't control, so remote access, DNS and the public website were designed around that, with a fallback written down.
- **Decisions are written down.** Each significant choice has a numbered entry saying what was decided and why.

## Security note

No passwords, keys, public IP addresses or firewall exports are stored in this repository. Internal addresses are RFC 1918 and not reachable from the internet.
