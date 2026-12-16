# Architecture

This document explains how the lab is put together and why. Each major choice has a numbered entry in [decisions.md](decisions.md); the numbers in brackets below point to those entries.

## Goals

1. Run a small enterprise in miniature: segmented network, Active Directory, a real two-tier PKI, tiered administration, remote access, and eventually hybrid identity and a cloud site.
2. Build it the way it would be built at work: least privilege, documented decisions, scripts over clicking, and a recovery plan.
3. Keep it all in Git so the design can be reviewed without logging into the lab.

## Constraints

- **The lab sits behind a residential router I don't administer.** fw01's WAN takes a DHCP address from that network, and port forwards need someone else's help. This shaped the remote access design (see [Remote access](#remote-access)).
- **One hypervisor, 24 GB RAM.** Every VM has to earn its memory, which is why the domain controller and CA run Server Core.
- **Evaluation licenses** on the Windows VMs. Expiry dates are tracked as watch items.

## Platform

| Layer | Choice |
|---|---|
| Hypervisor | Proxmox VE 9 on a single host (pve01), local LVM-thin storage, 1 TB drive planned as backup target |
| Firewall / router | pfSense CE (fw01) |
| Switching | Netgear GS308E, 802.1Q VLANs |
| Directory | Active Directory, Windows Server 2025 |
| PKI | AD CS: offline root + enterprise issuing CA |
| Remote access | WireGuard on pfSense |
| Web (planned) | Debian, nginx, Keycloak federated to AD over LDAPS [009] |

## Firewall and segmentation

The lab uses 172.20.0.0/16, carved into one /24 per zone (the third octet matches the VLAN ID). 172.31.0.0/16 is held back for a future AWS VPC so the two never overlap. Diagram and address plan: [network-diagram.md](network-diagram.md).

| Zone | Contents | Policy |
|---|---|---|
| LAN / Management | Proxmox, firewall GUI, jump host | Admin access only |
| VLAN 20 SERVERS | DC01, CA01, ROOTCA01, MGMT01 | Reached only on the ports each service needs |
| VLAN 30 CLIENTS | Domain workstations | Can reach AD/DNS and the CA's enrollment and revocation endpoints |
| VLAN 40 DMZ | WEB-01 (planned) | Outbound to DC01 on TCP 636 (LDAPS) only |

Inter-VLAN traffic to private ranges is **blocked by default** and opened one flow at a time [004]. Examples:

- CLIENTS to CA01: TCP 80 for CRL and AIA downloads, plus a `CA_RPC` alias (TCP 135 and 49152 to 65535) for certificate enrollment. Enrollment uses RPC, not HTTP, which is easy to miss when writing the rules.
- DMZ to DC01: TCP 636 only, so a compromised web server can bind to LDAPS but nothing else (planned).

DNS: fw01's resolver serves the lab and forwards the AD zone to DC01 with a domain override [008]. The firewall's own hostname is deliberately outside the AD domain, so name resolution for the firewall doesn't depend on the domain controller being up.

## Identity: Active Directory

- Single forest and domain on Windows Server 2025 **Core** (DC01) [005], administered over SSH with PowerShell as the remote shell.
- OU structure is built by script (`New-OUStructure.ps1`), and the default Users and Computers containers are redirected into it, so nothing lands in an unmanaged container.
- **Domain join is delegated**: `MachineAccountQuota` is 0, and the right to join computers is delegated on the workstation OU (`DomainJoin-Workstations.ps1`).

### Tiered administration

Admin accounts follow the Microsoft tier model [007]. Each person gets separate accounts per tier, and an account never logs on below its tier.

| Tier | Account pattern | Scope |
|---|---|---|
| Tier 0 | `t0-<user>` | AD, PKI. Member of Protected Users. Used only on DC01 over SSH or from the Tier 0 management VM. |
| Tier 1 | `t1-<user>` | Member servers |
| Tier 2 | `t2-<user>` | Workstations (local admin on clients) |
| Standard | `<user>` | Day-to-day work, no admin rights |

The built-in Administrator is kept as a break-glass account. RSAT is not installed on workstations on purpose: using it would mean typing Tier 0 credentials on a Tier 2 machine. Next steps are logon restrictions (deny-logon GPOs or authentication policy silos) so the tiers are enforced, not just agreed to.

## PKI

```mermaid
flowchart TB
    root["ROOTCA01<br/>Offline root CA<br/>powered off"]
    issuing["CA01<br/>RWG Issuing CA 01<br/>enterprise CA"]
    root -- "signs" --> issuing
    issuing --> k["Kerberos Authentication<br/>(domain controllers)"]
    issuing --> w["Workstation<br/>(autoenrolled by domain computers)"]
    issuing --> ws["Web Server<br/>(manual requests: pfSense, Proxmox, WEB-01)"]
```

- **Two tiers** [010, 011]. The root CA lives on a VM that stays powered off. It is started only to sign the issuing CA's certificate or republish its CRL. The issuing CA is an enterprise CA joined to the domain.
- **Revocation** is published over HTTP (CRL and AIA) on an internal name, so any client can check it. IIS on CA01 serves it from a `/CertEnroll` virtual directory that maps to `C:\PKI`, not the default `CertSrv\CertEnroll` folder, so files meant for download go in `C:\PKI`.
- **Web UIs:** the pfSense and Proxmox web interfaces use Web Server certificates issued by CA01 (fw01.lab.rwglover.com and pve01.lab.rwglover.com), replacing their self-signed defaults, so browsers that trust the lab root show them as secure.
- **Autoenrollment** [013] is driven by a domain-level GPO, and the Windows 11 client enrolled its Workstation certificate without any manual step.
- **LDAPS** on DC01 uses a CA-issued certificate. Verified with a TLS 1.3 handshake from CA01.
- **Known maintenance date:** the root CRL expires **29 May 2027**. The root has to be brought online and the CRL republished before then, or certificate validation fails lab-wide. A scheduled health check (`Test-PKIHealth.ps1`, planned) will warn at 60 and 30 days.

## Remote access

WireGuard runs on fw01 (UDP 51820, tunnel 172.20.99.0/24), with one peer per device and a rule allowing the tunnel to reach the lab supernet [012]. Dynamic DNS keeps a stable name for the endpoint.

Status: works from inside the home network. Off-site use needs a UDP 51820 forward on the upstream router, which I don't control yet. Until then, a few devices on the home network reach the lab through temporary per-host WAN rules [006]. Each one needs three things to work (a WAN pass rule, a static route on the device, and a DNS resolver access-list entry), which is a good argument for retiring them in favour of WireGuard. If the upstream forward stays out of reach, the fallback is an outbound-only overlay. Tailscale now runs on RWGCMD01 only (no subnet router or exit node), so a remote device reaches that one workstation over Remote Desktop and nothing else in the lab [014].

## Automation jump host (AGENT01)

A dedicated laptop runs automation against the lab, including an AI assistant that executes commands, so admin work doesn't depend on a personal machine. Its design limits the damage if it is ever compromised:

- **Not domain-joined**, and holds no Tier 0 credentials.
- SSH with keys into scoped, per-target accounts on the servers; password SSH disabled where possible; JEA endpoints under evaluation.
- Wired only (Wi-Fi off), so the firewall is the single path into the lab. Planned: its own VLAN allowing only SSH and HTTPS to named hosts, with its logins logged.
- Everything it runs lives in this repository.

## Operations

| Area | Current | Planned |
|---|---|---|
| Backups | Manual vzdump to the VM disk; runbook ready [017] | Nightly backups of DC01, CA01 and MGMT01 to a dedicated 1 TB drive, protected copies of ROOTCA01, monthly offline drive, quarterly DC01 restore test ([runbook](runbooks/proxmox-backup.md)) |
| Monitoring | Ops portal written (`portal/`: CRL, certificate and Proxmox status), not deployed yet [016] | Zabbix or LibreNMS with Grafana. Alerts on DC health, CRL and certificate expiry, firewall, disk, WireGuard handshakes |
| Config as code | PowerShell scripts in Git | VM templates (cloud-init, sysprep), Terraform with the Proxmox provider, Ansible, Pester and PSScriptAnalyzer in GitHub Actions |
| Drift | None | Weekly `Get-ADDrift.ps1`: privileged group baseline, dcdiag summary, stale computers |

## Known risks

| Risk | Impact | Mitigation |
|---|---|---|
| Single domain controller | AD and lab DNS go down with DC01 | Backups now; second DC in AWS later |
| Root CRL expiry (May 2027) | Lab-wide certificate failures | Calendar reminder now, automated check planned |
| Evaluation licenses | VMs stop working when they lapse | Expiry tracked; check with `slmgr /dlv` |
| Upstream router not under my control | Blocks off-site VPN and public website | Overlay VPN fallback; documented dependency |
| Single hypervisor, 24 GB RAM | No HA, limited headroom | Core editions, right-sized VMs, backups |
