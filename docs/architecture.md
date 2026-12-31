# Architecture

This document explains how the lab is put together and why. Each major choice has a numbered entry in [decisions.md](decisions.md); the numbers in brackets below point to those entries.

## Goals

1. Run a small enterprise in miniature: segmented network, Active Directory, a real two-tier PKI, tiered administration, remote access, and eventually hybrid identity and a cloud site.
2. Build it the way it would be built at work: least privilege, documented decisions, scripts over clicking, and a recovery plan.
3. Keep it all in Git so the design can be reviewed without logging into the lab.

## Constraints

- **The lab sits behind a residential router I don't administer.** fw01's WAN takes a DHCP address from that network, and port forwards need someone else's help. This shaped the remote access design (see [Remote access](#remote-access)).
- **One hypervisor, 24 GB RAM** (32 GB planned). Every VM has to earn its memory, which is why the domain controller and CA run Server Core and the ops portal is a 512 MB container.
- **Evaluation licenses** on the Windows VMs. Expiry dates are tracked as watch items.

## Platform

| Layer | Choice |
|---|---|
| Hypervisor | Proxmox VE 9 on a single host (pve01), local LVM-thin storage (~465 GB), 1 TB drive planned as backup target |
| Firewall / router | pfSense CE (fw01) |
| Switching | Netgear GS308E, 802.1Q VLANs |
| Directory | Active Directory, Windows Server 2025 |
| PKI | AD CS: offline root + enterprise issuing CA |
| Remote access | WireGuard on pfSense; Tailscale on the management workstation only |
| Ops portal | FastAPI + HTMX behind Caddy on mon01, read-only [016, 025] |
| Monitoring | Zabbix 8.0 LTS, Grafana and rsyslog on mon01, read-only [025, 027, 031] |
| Web (planned) | Debian, nginx, Keycloak federated to AD over LDAPS [009] |
| Cloud site | Vultr: Debian gateway gw01 and DC02, reached by outbound WireGuard [018] |
| Security monitoring (planned) | Wazuh all-in-one plus a small tier-aware responder [019] |

## Firewall and segmentation

The lab uses 172.20.0.0/16, carved into one /24 per zone (the third octet matches the VLAN ID). The Vultr tunnel uses 172.20.98.0/24. 172.31.0.0/16 is held back for cloud networks: the Vultr VPC is 172.31.20.0/24, so lab-wide rules for 172.20.0.0/16 never reach DC02 by accident. Its firewall rules are opened one flow at a time, and admin VPN peers can't reach it [018]. Diagram and address plan: [network-diagram.md](network-diagram.md).

| Zone | Contents | Policy |
|---|---|---|
| LAN / Management | Proxmox, firewall GUI, management workstation, ops portal, monitoring server | Admin access only |
| VLAN 20 SERVERS | DC01, CA01, ROOTCA01, MGMT01 | Reached only on the ports each service needs |
| VLAN 30 CLIENTS | Domain workstations | Can reach AD/DNS and the CA's enrollment and revocation endpoints |
| VLAN 40 DMZ | WEB-01, change-dev01 (planned) | Outbound to DC01 on TCP 636 (LDAPS) only [022] |
| Cloud | gw01, DC02 | Site-to-site tunnel started by fw01; DC02 has no public interface |

Inter-VLAN traffic to private ranges is **blocked by default** and opened one flow at a time [004]. Examples:

- CLIENTS to CA01: TCP 80 for CRL and AIA downloads, plus a `CA_RPC` alias (TCP 135 and 49152 to 65535) for certificate enrollment. Enrollment uses RPC, not HTTP, which is easy to miss when writing the rules.
- DMZ to DC01: TCP 636 only, so a compromised web server can bind to LDAPS but nothing else (planned).

DNS: fw01's resolver serves the lab and forwards the AD zone to DC01 with a domain override [008]. Everything else goes to Cloudflare over DNS over TLS, because the upstream router intercepts and rewrites plain DNS [021]. The firewall's own hostname is deliberately outside the AD domain, so name resolution for the firewall doesn't depend on the domain controller being up.

## Identity: Active Directory

- Single forest and domain on Windows Server 2025 **Core** (DC01) [005], administered over SSH with PowerShell as the remote shell.
- OU structure is built by script (`New-OUStructure.ps1`), and the default Users and Computers containers are redirected into it, so nothing lands in an unmanaged container.
- **Domain join is delegated**: `MachineAccountQuota` is 0, and the right to join computers is delegated on the workstation OU (`DomainJoin-Workstations.ps1`).

### Tiered administration

Admin accounts follow the Microsoft tier model [007]. Each person gets separate accounts per tier, and an account never logs on below its tier.

| Tier | Account pattern | Scope |
|---|---|---|
| Tier 0 | `t0-<user>` | AD, PKI. Member of Protected Users. Used from MGMT01 only [024, 033]. fw01 rejects SSH, Remote Desktop and WinRM from RWGCMD01 to Tier 0 servers. |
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
- **Web UIs:** the pfSense and Proxmox web interfaces use Web Server certificates issued by CA01 (fw01.lab.rwglover.com and pve01.lab.rwglover.com, with their IPs as SANs), replacing their self-signed defaults, so browsers that trust the lab root show them as secure. The CSRs were made on each appliance, so the private keys never left them. The ops portal's certificate (ops01.lab.rwglover.com) was issued the same way [016]; its key was copied to mon01 when the portal moved there [025].
- **Autoenrollment** [013] is driven by a domain-level GPO, and DC01 and CA01 enrolled their certificates without any manual step. The Windows 11 client left the domain (it is now RWGCMD01 [014]) before its Workstation certificate was rechecked, so a domain client VM will confirm that part.
- **LDAPS** on DC01 uses a CA-issued certificate. Verified with a TLS 1.3 handshake from CA01.
- **Known maintenance date:** republish the root CRL before **29 May 2027** (the live CRL's hard expiry, its nextUpdate, is 1 June 2027). The root has to be brought online and the CRL republished before then, or certificate validation fails lab-wide. The ops portal warns at 60 days and goes red at 30, and it watches the issuing CA's base (weekly) and delta (daily) CRLs and the web UI and LDAPS certificates too.

## Remote access

WireGuard runs on fw01 (UDP 51820, tunnel 172.20.99.0/24), with one peer per device and a rule allowing the tunnel to reach the lab supernet [012]. Dynamic DNS keeps a stable name for the endpoint.

Status: works from inside the home network. Off-site use needs a UDP 51820 forward on the upstream router, which I don't control yet. Until then, a few devices on the home network reach the lab through temporary per-host WAN rules [006]. Each one needs three things to work (a WAN pass rule, a static route on the device, and a DNS resolver access-list entry), which is a good argument for retiring them in favour of WireGuard. If the upstream forward stays out of reach, the fallback is an outbound-only overlay. Tailscale now runs on RWGCMD01 only (no subnet router or exit node), so a remote device reaches that one workstation over Remote Desktop and nothing else in the lab [014].

## Management workstation (RWGCMD01)

RWGCMD01 is a ThinkPad that manages the lab and runs automation against it, including an AI assistant that executes commands. It took over the planned AGENT01 jump host's role [023]. Its design limits the damage if it is ever compromised:

- **Not domain-joined**, so it caches no domain passwords.
- SSH with keys into scoped, per-target accounts on servers outside Tier 0; password SSH disabled where possible; JEA endpoints under evaluation.
- Wired only (Wi-Fi off), so the firewall is the single path into the lab. Off-site, it is reached over Tailscale Remote Desktop only [014].
- It can't log on to Tier 0 servers directly: its SSH key is gone from all of them [032, 033], and fw01 rejects SSH, Remote Desktop and WinRM from it [033]. It still manages pve01 and opens MGMT01 through the pve01 web shell, so it is still treated as a Tier 0 device.
- Everything it runs lives in this repository.

## Ops portal

`portal/` is one read-only page that answers "is anything in the lab about to break?" [016]. It shows the root, base and delta CRLs, the expiry of the fw01, pve01 and LDAPS certificates, and Proxmox CPU, memory, storage, guests and the last backup result.

- It runs on mon01 on the Management LAN (172.20.10.31), next to Zabbix and Grafana, and keeps its own name, https://ops01.lab.rwglover.com, from the small LXC it ran on until 2026-12-29 [025]. A first plan put it in the DMZ, which would have meant firewall paths from the DMZ into the hypervisor and the CA. On the Management LAN it needs none.
- Every credential is read-only: a Proxmox API token with the PVEAuditor role, plain HTTP for CRLs, and TLS handshakes for certificate expiry.
- Caddy terminates TLS with a CA01 certificate and asks for basic auth; the app listens on 127.0.0.1 only. When Keycloak exists, oauth2-proxy replaces basic auth.
- Tests build their own throwaway CAs, CRLs and TLS listener, so CI runs them with no lab access.

## Off-site domain controller

DC01 is a single point of failure, and the hypervisor's own disk is no place for its only backup. A small cloud site on Vultr [018] fixes both. Since 2026-12-20, DC02 replicates with DC01 and the first off-site backup has run [020]. On 2026-12-21 a restore from gw01 and a DC01-down failover test both passed.

```mermaid
flowchart LR
    fw["fw01<br/>tun_wg1 172.20.98.1"] -- "WireGuard, started from home<br/>(keepalive)" --> gw["gw01 (Debian)<br/>172.20.98.2<br/>restic REST server, append-only"]
    gw --- vpc["Vultr VPC lab-vpc<br/>172.31.20.0/24"]
    vpc --- dc02["DC02<br/>AD DS + DNS<br/>172.31.20.4, no public interface"]
    dc01["DC01"] -. "AD replication<br/>site link HOME-VULTR" .-> dc02
    dc01 -. "system-state backup" .-> gw
```

- **No inbound connection from the internet.** The upstream router can't forward ports, so fw01 opens the tunnel outbound and keeps it alive. gw01 is the only cloud host with a public address, and its own address gets no path into the lab. Only AD replication (DC02 ↔ DC01), backup uploads (DC01, CA01 and RWGCMD01 → gw01) DC02's syslog to mon01, and SSH from MGMT01 to DC02 and gw01 [033] cross the tunnel.
- **Two different protections.** DC02 is a live replica in its own AD site, so the domain survives losing DC01. Separate nightly system-state backups, sent by `scripts/Backup-SystemStateOffsite.ps1` to an append-only restic store on gw01 [020], cover the case a replica can't: a bad change that replicates everywhere. restic encrypts on DC01, and the key never goes to gw01.
- **The same store also takes RWGCMD01 and the GitHub repos.** `scripts/Backup-WorkstationOffsite.ps1` sends them daily with their own login and password, so neither machine can read the other's backups [028]. CA01 sends its database, key and configuration nightly the same way (`scripts/Backup-CAOffsite.ps1`) [029]. Each job reports its result to mon01, where Zabbix alerts on a failure or on silence [030].
- **DC02 and gw01 are Tier 0.** The cloud account uses MFA, and DC02 is never rolled back from a provider snapshot, which would cause a USN rollback. If it breaks, it is rebuilt and promoted again.

## Security monitoring (planned)

Wazuh all-in-one on one VM, fed by Sysmon and an audit policy GPO on the Windows hosts [019]. Wazuh sees Tier 0 hosts, so it is managed as Tier 0, and active response is off on Tier 0 agents. DMZ hosts are not enrolled, so the DMZ still reaches only DC01 on TCP 636. A small responder ("Sentinel") adds the part that is specific to this lab: containment that respects the tiers. Tier 0 hosts are observe-only. A suspect Tier 1 or 2 host can be isolated through a pfSense quarantine alias and a Proxmox token limited to those VMs' pool. It waits for the RAM upgrade and for backups with a tested restore.

## Operations

| Area | Current | Planned |
|---|---|---|
| Backups | One-off vzdump of DC01 and CA01 to the VM disk (not restore-tested); runbook ready [017]. Nightly off-site system state of DC01 to gw01, running since 2026-12-20, with a file-level restore test passed [020]. Daily off-site backups of CA01's database and key [029] and of RWGCMD01 with the GitHub repos [028] | Nightly backups of DC01, CA01 and MGMT01 to a dedicated 1 TB drive, protected copies of ROOTCA01, monthly offline drive and a quarterly DC01 restore test ([runbook](runbooks/proxmox-backup.md)) |
| Monitoring | Ops portal live on mon01 (`portal/`: CRL, certificate and Proxmox status) [016]. Zabbix 8.0 LTS on mon01 polling pve01 (read-only token), fw01 (SNMPv3, per-interface traffic [026]), the switch (ping), DC01 and CA01, with alerts when DC01's LDAP or CA01's HTTP stops answering ([runbook](runbooks/mon01-zabbix.md)) [025]. Syslog from fw01, DC01 and DC02 to rsyslog on mon01, with alerts on lockouts, a cleared audit log and failed fw01 web logins [027]. Grafana dashboards for uptime, bandwidth and disk at https://mon01.lab.rwglover.com/grafana/ ([runbook](runbooks/grafana.md)) [031] | Alerts on DC health, firewall, disk, WireGuard handshakes |
| Security | Defender on Windows hosts | Wazuh with Sysmon, tier-aware containment [019] |
| Config as code | PowerShell scripts in Git | VM templates (cloud-init, sysprep), Terraform with the Proxmox provider, Ansible, Pester and PSScriptAnalyzer in GitHub Actions |
| Drift | None | Weekly `Get-ADDrift.ps1`: privileged group baseline, dcdiag summary, stale computers |

## Known risks

| Risk | Impact | Mitigation |
|---|---|---|
| Single domain controller | AD and lab DNS go down with DC01 | DC02 on Vultr replicates AD, and fw01's resolver forwards the AD zone to DC02 as well as DC01 [018]; DC01-down failover tested 2026-12-21 |
| Root CRL expiry (May 2027) | Lab-wide certificate failures | Ops portal warns at 60 days and goes red at 30 [016]; republish by 29 May 2027 |
| Evaluation licenses | VMs stop working when they lapse | Expiry tracked; check with `slmgr /dlv` |
| Upstream router not under my control | Blocks off-site VPN and public website, and rewrites plain DNS | Outbound-only designs (Tailscale, fw01 → gw01 tunnel), DNS over TLS [021]; documented dependency |
| Single hypervisor, 24 GB RAM | No HA, limited headroom | Core editions, right-sized VMs, backups; 32 GB upgrade planned |
| Backups on the same disk as the VMs | One disk failure loses VMs and backups together | Dedicated backup drive and offline copy [017], off-site copy [020] |
| A domain controller in someone else's cloud | Tier 0 exposure outside the house | No public interface, MFA on the account, tunnel to the lab only, never restored from snapshot |
