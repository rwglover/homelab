# Decision Log

Every design change gets a numbered entry. Numbers are never reused, and an entry that is replaced stays here and points to the one that replaces it.

Each entry uses the same fields, in this order:

- **Date:** when the decision was made.
- **Context:** the problem or situation that forced a choice.
- **Decision:** what was chosen. Fixes found while building it go here too.
- **Why:** the reasons, then any trade-off accepted.
- **Verified:** how it was checked and when, or what is still pending.

Headings end in *(planned)* until what they describe is running, and in *(temporary)* for a stopgap with a planned replacement. Bracketed numbers such as [009] point to other entries.

## 001 – Lab address space: 172.20.0.0/16

**Date:** 2026-11-19

**Context:** The upstream home network uses the 10.0.0.0/8 private range, so no 10.x subnet is safe for the lab.

**Decision:** All lab networks behind pfSense use 172.20.0.0/16, one /24 per VLAN. 172.31.0.0/16 is held back for cloud networks.

**Why:** Overlapping subnets on pfSense WAN and LAN break routing. 172.31.0.0/16 is kept out of the lab because it's the AWS default VPC range and is reserved for a site-to-site VPN to the cloud (now the Vultr VPC [018]).

**Verified:** Lab VLANs reach the internet through fw01's WAN with no routing overlap [004].

## 002 – Proxmox management moved into the lab network

**Date:** 2026-11-23

**Context:** The plan was to keep Proxmox management on the home network as a lockout fallback, but the home switch had no free port.

**Decision:** Proxmox management moved to 172.20.10.10/24 behind pfSense.

**Why:** It was the only port available. Trade-off: if pfSense fails, the web UI is unreachable, so the fallback is local console access over HDMI.

**Verified:** The Proxmox web interface loads at 172.20.10.10:8006 from the lab [006, 012].

## 003 – Proxmox repositories

**Date:** 2026-11-23

**Context:** On Proxmox VE 9.2, the enterprise repos were active and the Debian repos were disabled.

**Decision:** Disabled the enterprise and Ceph enterprise repos, enabled pve-no-subscription and the Debian main and security repos, then ran a full upgrade.

**Why:** No subscription, and the host needs Debian security patches.

**Verified:** Not recorded at the time.

## 004 – VLAN segmentation

**Date:** 2026-11-23

**Context:** Servers, clients and internet-facing hosts need separate trust zones, and they all share one switch and one hypervisor.

**Decision:**
- Management stays untagged (172.20.10.0/24). VLANs 20 SERVERS, 30 CLIENTS and 40 DMZ are tagged on a trunk from pfSense through a GS308E to a VLAN-aware Proxmox bridge.
- Each VLAN may reach pfSense DNS and the internet, and is blocked from all RFC1918 ranges (alias PRIVATE_NETS). Flows between zones are opened one at a time.

**Why:** Default deny between zones limits what a compromised host can reach. Management stays untagged because tagging it risks locking out pfSense, the switch and Proxmox at once.

**Verified:** A test container on VLAN 20 got a DHCP lease, resolved DNS and reached the internet, and failed to reach management (172.20.10.10).

## 005 – First domain controller: DC01

**Date:** 2026-11-26

**Context:** The lab needs a directory for identity and DNS, and the planned enterprise CA needs a domain to join.

**Decision:**
- Windows Server 2025 (Server Core, Evaluation) as the first DC of a new forest, **ad.rwglover.com** (NetBIOS RWGLOVER), with AD-integrated DNS.
- Proxmox VM 101: 2 vCPU, 2 GB RAM, 32 GB disk, UEFI with vTPM, VirtIO SCSI and network. Static IP 172.20.20.10 on VLAN 20 SERVERS. DNS forwarder 172.20.20.1 (pfSense). Promoted with `scripts/Install-DC.ps1` (dry run by default, `-Commit` to apply).
- Fixed during the build: the network adapter was missing because the VirtIO NetKVM driver wasn't loaded during setup, so it was installed with `pnputil`. Windows Update failed (0x80240438) because DNS was set to IPv6 placeholder addresses, so DNS was set to pfSense explicitly.

**Why:**
- Server Core keeps the footprint small and forces management through PowerShell and RSAT.
- A subdomain of a domain I own avoids `.local` and keeps the public rwglover.com free for the website and Microsoft 365 hybrid identity.

**Verified:** Get-ADDomain, DNS forwarder and external name resolution all pass, and DFSR event 4602 confirms SYSVOL initialized. dcdiag flags DFSREvent for events logged during promotion, which clears after 24 hours.

## 006 – Wi-Fi admin access to the lab (temporary)

**Date:** 2026-11-26

**Context:** The admin laptop needs to reach the lab over home Wi-Fi, not only by Ethernet on the lab switch.

**Decision:**
- Removed the "Block private networks" rule on pfSense WAN.
- Added a WAN pass rule: source the admin laptop's reserved home address → 172.20.0.0/16.
- Added a persistent route on the laptop: 172.20.0.0/16 via pfSense's WAN address.
- Reserved both addresses on the upstream router.
- Planned replacement: WireGuard on pfSense for remote admin access from anywhere [012].

**Why:** It was the quickest way in that allows only one host. Trade-off: access depends on a fixed IP and only works inside the house. The bogon block stays in place.

**Verified:** Over Wi-Fi, pinged pfSense (172.20.10.1) and Proxmox (172.20.10.10), and loaded the Proxmox web interface.

## 007 – Admin account tiering

**Date:** 2026-11-26

**Context:** The built-in Administrator was being used for daily work.

**Decision:** Created t0-rglover in RWG/Admin/Tier0 as the day-to-day Domain Admin account (marked sensitive, cannot be delegated). The built-in Administrator got a 25+ character random password stored in a password manager and is reserved for break-glass recovery. It stays enabled.

**Why:** Separating named admin accounts by tier limits credential exposure and gives an audit trail tied to a person.

**Verified:** Signed in over SSH as t0-rglover, and whoami /groups shows Domain Admins.

## 008 – Lab DNS design

**Date:** 2026-11-26

**Context:** Clients, the firewall and the admin laptop need to resolve the AD domain without making pfSense authoritative for it.

**Decision:**
- pfSense renamed to fw01.lab.rwglover.com. It deliberately doesn't use the AD domain, so its resolver doesn't shadow ad.rwglover.com.
- DNS Resolver Domain Override: ad.rwglover.com → 172.20.20.10 (DC01).
- CLIENTS and SERVERS DHCP hand out DC01 as DNS and ad.rwglover.com as the domain suffix.
- pfSense upstream DNS is 1.1.1.1 and 9.9.9.9, with the upstream router's DHCP-provided DNS override disabled. (Upstream queries now go over TLS [021].)
- Resolver access list allows the admin laptop's home address (/32) on Wi-Fi.

**Why:** AD records stay authoritative on the DC, and lab DNS doesn't depend on the home router.

**Verified:** From the Wi-Fi laptop, nslookup through 172.20.10.1 resolves dc01.ad.rwglover.com and fw01.lab.rwglover.com.

## 009 – Website login: Keycloak (planned)

**Date:** 2026-11-27

**Context:** rwglover.com needs every page behind a login, a contact form for visitors without one, and no paid services.

**Decision:** Self-hosted Keycloak in VLAN 40 DMZ as the site's sign-in server.
- AD accounts federate from DC01 over LDAPS (TCP 636) with a certificate from CA01.
- Visitor accounts are local Keycloak users I create, with password plus TOTP.
- Admin accounts can sign in with CA01-issued user certificates.
- Public HTTPS uses Let's Encrypt, since outside browsers won't trust ROOTCA01.
- Build order: ROOTCA01 → CA01 → Keycloak.

**Why:** Free and self-hosted, uses the lab's AD and PKI instead of a separate user store, and mirrors enterprise SSO. Trade-off: one pfSense rule from the DMZ to DC01 on TCP 636 opens a hole in the DMZ's block on private ranges.

**Verified:** Not built. The PKI and LDAPS prerequisites are done [011, 013].

## 010 – Offline root clock and time zone

**Date:** 2026-11-30

**Context:** CA01's certificate failed validation as "not yet valid." ROOTCA01 is offline and can't sync time, and Windows defaulted to Pacific while Proxmox presents the hardware clock in local Mountain time, so the root's clock ran one hour fast.

**Decision:**
- Set every lab server to Mountain Standard Time. ROOTCA01's clock gets checked against a reference before every signing or CRL publication.
- Fixed at the same time: ROOTCA01's CRL publication path had been set to the certificate naming pattern (%1_%3%4.crt), so the CRL overwrote the root certificate file. Corrected CRLPublicationURLs and CACertPublicationURLs, re-exported the root certificate, re-published it to AD, and re-signed CA01 (request 5).

**Why:** An offline CA has no time source, so a wrong clock silently produces certificates and CRLs that aren't valid yet.

**Verified:** certutil -verify -urlfetch on CA01.crt shows the correct HTTP AIA and CDP URLs and passes the revocation check.

## 011 – Issuing CA online, client access by tier

**Date:** 2026-11-30

**Context:** With CA01's certificate signed by the root [010], the issuing CA could go online. Workstations also needed a way to join the domain and be administered without Domain Admin.

**Decision:**
- CA01 "RWG Issuing CA 01" is installed as the enterprise subordinate CA: weekly base CRL, daily delta CRL, 2-year maximum certificate validity, auditing enabled. CRLs and the AIA certificate are published to http://pki.ad.rwglover.com/CertEnroll.
- pfSense allows CLIENTS → CA01 on TCP 80 for CRL and AIA downloads.
- Delegated domain join: group T2-DomainJoin holds the minimum rights on OU=Workstations, and ms-DS-MachineAccountQuota is set to 0.
- Created t2-rglover (workstation admin) and rglover (standard user). T0 accounts are not used on workstations.

**Why:** RDP to WIN11-CLIENT as t0-rglover was blocked by Protected Users (NTLM from a non-domain laptop). That's the intended outcome under tiering, so access goes through Tier 2 instead.

**Verified:** certsvc is running on CA01, the delta CRL returns HTTP 200 over pki.ad.rwglover.com, and WIN11-CLIENT is joined to the domain.

## 012 – WireGuard remote access

**Date:** 2026-12-01

**Context:** Admin access was limited to the house through per-device WAN rules and static routes [006], and that doesn't work for devices that can't add routes (Android tablet).

**Decision:**
- WireGuard on pfSense (tun_wg0, UDP 51820), with tunnel network 172.20.99.0/24 and one /32 per device (phone .2, tablet .3).
- Split tunnel: clients route only 172.20.0.0/16 through the VPN and use DC01 (172.20.20.10) for DNS.
- Dynamic DNS: a DuckDNS name, updated by pfSense through a custom DuckDNS URL. The registrar's DNS API isn't available for this account.
- Firewall: WAN allows UDP 51820 to the WAN address, and the WireGuard interface allows 172.20.99.0/24 → 172.20.0.0/16.

**Why:** One VPN replaces per-device rules and routes, works on any device with a WireGuard client, and can work off-site once the port is forwarded.

**Verified:** On home Wi-Fi, the tablet connected through the tunnel and loaded the Proxmox web interface (172.20.10.10:8006). Pending: a UDP 51820 port forward to pfSense on the upstream router, which needs its owner's admin access. Until then, clients use pfSense's WAN address as the endpoint at home, and off-site access goes through Tailscale on one workstation [014].

## 013 – Certificate templates, autoenrollment and LDAPS

**Date:** 2026-12-01

**Context:** The two-tier PKI was issuing, but nothing in the domain was using it yet.

**Decision:**
- Published on CA01: Kerberos Authentication (DCs), Workstation Authentication (Domain Computers granted AutoEnrollment), Web Server (manual requests for web interfaces).
- GPO "PKI - Certificate Autoenrollment" linked at the domain root (AEPolicy 7: enroll, renew, update).
- pfSense: CLIENTS → CA01 allowed on TCP 135 and 49152–65535 (alias CA_RPC) for enrollment, in addition to TCP 80 for CRLs.
- Fixed during the rollout: WIN11-CLIENT didn't enroll at first. Enrollment uses RPC to the CA, which the CLIENTS rules blocked; only HTTP had been allowed. The CA_RPC rule is the fix.

**Why:** LDAPS is a prerequisite for Keycloak federation, and autoenrollment keeps machine certificates issued and renewed without manual work.

**Verified:** DC01 and CA01 auto-enrolled. A TLS handshake to dc01.ad.rwglover.com:636 from CA01 validated the full chain over TLS 1.3. WIN11-CLIENT was never rechecked: it left the domain when it became the standalone RWGCMD01 [014], which trusts the lab PKI by a manual chain import instead. Workstation autoenrollment gets confirmed when a domain client VM returns to CLIENTS.

## 014 – RWGCMD01 management workstation and Tailscale

**Date:** 2026-12-13

**Context:** WIN11-CLIENT, a physical Dell XPS, became the main machine for managing the lab. AGENT01 is moving from its laptop into a VM. Off-site access was still blocked because the upstream router can't forward UDP 51820.

**Decision:**
- Renamed WIN11-CLIENT to RWGCMD01. It stays a standalone (workgroup) machine, like AGENT01, and trusts the lab PKI by a one-time import of the CA chain (`certutil -ca.chain`). Its switch port moves from VLAN 30 to the Management LAN with a DHCP static mapping at 172.20.10.20.
- Built with `scripts/Initialize-RWGCMD01.ps1`: admin tools via winget, SSH key and host aliases, Remote Desktop with NLA.
- Tailscale on RWGCMD01 for off-site Remote Desktop. No subnet router or exit node. The RDP firewall rule only allows 100.64.0.0/10 (Tailscale) and 172.20.0.0/16 (lab).
- RSAT stays off this workstation (opt-in `-IncludeRsat` switch only). Tier 0 tools go on MGMT01 [007].

**Why:** It manages pfSense and Proxmox, which don't need AD, and it is reachable from off-site, so it should cache no domain credentials. A domain test client can come back as a VM. Tailscale makes an outbound connection, so it works without any change to the upstream router. Limiting it to one workstation keeps a remote device from reaching the whole lab.

**Verified:** 2026-12-15: on the Management LAN at 172.20.10.20 (static mapping; this also cleared an address clash at .25). CA chain imported, and the pfSense and Proxmox web interfaces load as secure with their CA01 certificates. Pending: first script run and Tailscale connection.

## 015 – SSH key logon for Tier 0 (temporary)

**Date:** 2026-12-14

**Context:** Tier 0 work on DC01 and CA01 is done over SSH as t0-rglover, which meant typing the Domain Admin password for every session. The Tier 0 management VM (MGMT01) that should be the source of those sessions isn't built yet.

**Decision:**
- Installed the public half of RWGCMD01's passphrase-protected ed25519 key (created by `scripts/Initialize-RWGCMD01.ps1` [014]) in `%ProgramData%\ssh\administrators_authorized_keys` on DC01 and CA01. That's the file OpenSSH on Windows uses for members of the local Administrators group.
- Added `dc01` and `ca01` aliases to RWGCMD01's SSH client config, logging in as t0-rglover.
- Planned replacement: build MGMT01, generate a Tier 0 key there, then remove RWGCMD01's key from both servers' `administrators_authorized_keys`.

**Why:** It stops the Domain Admin password being typed for every session until MGMT01 exists. Trade-off: until then, RWGCMD01 is acting as a Tier 0 device, which the tier model [007] doesn't allow. It's reachable from off-site over Remote Desktop through Tailscale [014], so whoever controls it and knows the key's passphrase can reach Domain Admin. Because the key sits in the shared administrators file, it's accepted for any administrator account on those servers, not only t0-rglover. Key logons also don't use NTLM, so Protected Users may not restrict them the way it blocked RDP in [011]. The Tier 0 logon restrictions have to be tested against SSH key logons, not just interactive sign-ins.

**Superseded** by [032]: the key was removed on 2026-12-22.

**Verified:** `ssh -o BatchMode=yes` to DC01 and CA01 returned each server's hostname without a password prompt.

## 016 – Lab ops portal on the Management LAN

**Date:** 2026-12-16

**Context:** A plan drafted with another AI put a status dashboard in the DMZ, with rules from the DMZ to pve01 on TCP 8006 and to CA01. It also assumed Keycloak already existed.

**Decision:**
- The portal (`portal/`) runs on ops01, a small Debian LXC on the Management LAN (172.20.10.30), not in the DMZ. (Moved to mon01 on 2026-12-29, same network [025].)
- It is read-only: a Proxmox API token with PVEAuditor, CRLs over HTTP from CA01, and certificate expiry read from TLS handshakes.
- Caddy terminates TLS with a CA01 Web Server certificate and requires basic auth. The app listens on 127.0.0.1 only. oauth2-proxy with Keycloak replaces basic auth once Keycloak is built.
- It tracks the root CRL (republish by 29 May 2027) as well as the issuing CA's base and delta CRLs.

**Why:** The DMZ is for internet-facing services and may reach DC01 on TCP 636 only [009]. An admin page that reads the hypervisor is internal, and on the Management LAN it needs no new firewall path into pve01.

**Verified:** 2026-12-16: deployed on ops01 (container 110, Debian 13, 512 MB) and reached at https://ops01.lab.rwglover.com from RWGCMD01 with a trusted CA01 certificate. Without a login Caddy returns 401. All checks show green: root, base and delta CRLs, the fw01, pve01 and LDAPS certificates, and Proxmox through the read-only token. ops01 reached CA01 on TCP 80 with no new rule. The live root CRL's nextUpdate is 1 June 2027 15:12 UTC. The CSR was pulled through a temporary SERVERS → ops01 TCP 8000 rule ("TEMP CSR pull - delete"), which was deleted on 2026-12-17.

## 017 – Proxmox backups and restore testing

**Date:** 2026-12-16

**Context:** Every VM lives on pve01's one disk. The only backup is a manual vzdump of DC01 and CA01 to `local` (2026-12-15), on that same disk and never restored. Four spare 1 TB 2.5" SATA drives are waiting for a USB dock or NAS.

**Decision:**
- Drive 1 becomes Proxmox directory storage `backup1` (ext4, `is_mountpoint`), holding backups only. Retention: 7 daily, 4 weekly, 3 monthly.
- Nightly job at 02:00 for DC01 (101), CA01 (102) and MGMT01 (104): snapshot mode, zstd.
- ROOTCA01 (103) stays out of the nightly job. It gets a manual stop-mode backup, marked protected, after every power-on, on both drives.
- Drive 2 (`backup2`) gets a separate monthly backup and is kept unplugged, for a 3-2-1 copy.
- Restore test every 3 months: restore DC01 to VM 901 with `link_down=1`, check AD services and SYSVOL in the console, then destroy it.
- Steps: [runbooks/proxmox-backup.md](runbooks/proxmox-backup.md).

**Why:** A backup on the VM disk doesn't survive a disk failure, and an untested backup is a guess. The offline root changes only when powered on, so nightly copies would add nothing but more copies of its key. A restored DC on the live VLAN would clash with DC01, so the test copy never gets a network link. Trade-off: vzdump files on a directory store aren't encrypted, so the drives hold Tier 0 secrets (`ntds.dit`, CA keys) and are handled as Tier 0 hardware. Without the QEMU guest agent the backups are crash-consistent, not VSS-consistent.

**Verified:** Pending: the drives aren't connected yet. A DC01 restore test can run now from the 2026-12-15 backup on `local`.

## 018 – Off-site DC02 on Vultr

**Date:** 2026-12-16

**Context:** DC01 is the only domain controller, and its only backups sit on the same hypervisor. The upstream router accepts no inbound connections, so a cloud site has to be reached by a tunnel the lab starts itself. The earlier plan put a second DC in AWS; Vultr is cheaper for one small Windows VM.

**Decision:**
- A small Debian gateway, gw01, on Vultr: WireGuard endpoint and an append-only restic REST server on its own block storage volume.
- fw01 starts a site-to-site WireGuard tunnel outbound to gw01 (tun_wg1, tunnel 172.20.98.0/24, persistent keepalive), so the site needs no inbound connection from the internet.
- DC02 (Windows Server 2025 Core), a second writable DC for ad.rwglover.com, in the Vultr VPC lab-vpc (172.31.20.0/24) with no public interface. AD site VULTR, site link HOME-VULTR at cost 100 and 15-minute replication.
- DC02 installs from an uploaded Windows Server 2025 evaluation ISO with the VirtIO drivers added, because the forest functional level is Windows2025Forest and Vultr's own images stop at Server 2022.
- Off-site backups of AD are a separate decision [020]. A replica is not a backup, so both exist.
- DC02 and gw01 are Tier 0 (gw01 holds AD backups and routes to DC02). The Vultr account uses MFA, and DC02 is never restored from a provider snapshot (USN rollback). It is rebuilt and re-promoted instead.
- The VPC sits inside the 172.31.0.0/16 cloud reservation [001], so lab-wide rules for 172.20.0.0/16 don't reach DC02 by accident.
- Firewall on tun_wg1, opened one flow at a time like the VLANs [004]:
  - DC02 ↔ DC01: AD replication only (TCP/UDP 53, 88, 464; TCP 135, 389, 445, 636, 3268–3269; RPC pinned to fixed ports on both DCs rather than the whole dynamic range: NTDS 50001 (`NTDS\Parameters\TCP/IP Port`), Netlogon 50002 (`Netlogon\Parameters\DCTcpipPort`), DFSR 50003 (`DfsrMachineConfig.RpcPortAssignment` in WMI; DFSR ignores a registry value). fw01's AD_TCP alias carries 50001:50003).
  - DC01 → gw01: the restic REST port only.
  - gw01's own address → lab: nothing.
  - WireGuard admin peers (172.20.99.0/24) → 172.31.20.0/24: blocked. DC02 is administered from MGMT01.

**Why:** It removes the single-DC risk and gives an off-site copy of AD without any change to the upstream router. A Linux gateway keeps the cloud DC off the internet entirely.

**Verified:** 2026-12-19: gw01 is built (Debian 12, VPC address 172.31.20.3) and the tunnel from fw01's tun_wg1 is up with a WireGuard handshake. The repo's `cloud/gw01/nftables.conf` is live on gw01, so SSH to it works only through the tunnel, and Vultr MFA is enforced. The DC02 install ISO is uploaded. 2026-12-20: DC02 promoted (DC02.ad.rwglover.com, AD site VULTR, 172.31.20.4 with gateway gw01, public interface disabled), with fw01 aliases and rules on tun_wg1 for the AD replication ports only. `repadmin /replsummary` shows no failures. DC01 now takes time from fw01 (its clock had drifted 65 seconds). fw01's resolver forwards ad.rwglover.com to DC02 as well as DC01. The install ISO was deleted from Vultr afterwards. 2026-12-21: DC01-down failover test passed. With DC01 suspended in Proxmox, `nltest /dsgetdc:ad.rwglover.com /force` on DC02 returned DC02 (site VULTR, GC, KDC, writable) and fw01's resolver still answered for ad.rwglover.com. After DC01 was resumed and its clock resynced, `repadmin /replsummary` showed 0 failures. `dcdiag` on DC02 passed except DFSREvent, which is expected in the first 24 hours after SYSVOL is shared. 2026-12-21: AD RPC pinned to 50001–50003 on DC01 and DC02 (both rebooted; all three ports listening, DFSR connected on 50003). fw01's AD_TCP alias went from 49152–65535 to 50001–50003, and the SERVERS rules DC01 → DC02 were cut from any port to the AD_TCP and AD_UDP aliases. `repadmin /replicate` succeeded in both directions afterwards.

## 019 – Security monitoring: Wazuh plus a small responder (planned)

**Date:** 2026-12-16

**Context:** The lab has no central view of security events, and ransomware on a workstation could reach file shares and backups. A fully custom agent and collector ("Sentinel") was specified first, and Wazuh was set aside because its indexer needs 8 GB of RAM.

**Decision:**
- Wazuh all-in-one on one VM in SERVERS (Ubuntu 24.04, 4 vCPU, 8 GB RAM, about 60 GB on the main SSD, 30-day retention), after pve01 moves to 32 GB. It collects from Tier 0 hosts, so it is managed as Tier 0.
- Sysmon and an audit policy GPO feed it from Windows hosts. New flows: agents → Wazuh on TCP 1514–1515, from SERVERS, CLIENTS and the Management LAN. DMZ hosts are not enrolled, because the DMZ may reach DC01 on TCP 636 only [009]; WEB-01 sends syslog another way or not at all until a separate decision.
- Active response is disabled on Tier 0 agents (DC01, CA01, ROOTCA01, MGMT01, DC02); they are observe-only.
- A small Sentinel responder handles containment, and it knows the tiers: Tier 0 hosts are never touched, and isolation only happens to Tier 1 and 2 hosts, through a pfSense quarantine alias and a Proxmox token scoped to their pool. Those credentials are set up by hand, held only by the responder, and never given to an AI agent.

**Why:** Wazuh covers collection, rules and dashboards, so the custom code shrinks to the part that's specific to this lab. Keeping automated actions off Tier 0 means a bad rule can't take down AD or the PKI.

**Verified:** Not built. Starts after scheduled backups with a tested restore.

## 020 – Off-site AD backups to gw01 in Vultr

**Date:** 2026-12-16

**Context:** DC01 is the only domain controller, and the only copy of AD lives on pve01. A second DC (DC02) is planned in Vultr, but a second DC isn't a backup: a bad delete or ransomware replicates to it within minutes.

**Decision:**
- gw01, a small Debian VPS in Vultr, ends a WireGuard tunnel that fw01 starts (172.20.98.0/24: fw01 .1, gw01 .2). fw01 dials out because the upstream router has no port forwards.
- DC01 writes a nightly system-state backup with wbadmin to a second local disk (E:), keeping 7 versions. `scripts/Backup-SystemStateOffsite.ps1` then sends it with restic to rest-server on gw01 (daily 03:30, after the 02:00 vzdump job in [017]), which listens on the tunnel address only and runs `--append-only --private-repos`. `scripts/Install-OffsiteBackup.ps1` sets this up on DC01 (dry run by default).
- restic encrypts before upload. The repository password lives on DC01 (SYSTEM and Administrators only) and in the password manager, never on gw01. Pruning runs on gw01 with the password typed by hand (`cloud/gw01/README.md`).
- gw01 and the backups are Tier 0: they hold a copy of the AD database.
- The Vultr VPC (lab-vpc) is 172.31.20.0/24, inside the 172.31.0.0/16 cloud reservation, so lab-wide rules for 172.20.0.0/16 don't reach DC02 by accident. Every path to it is opened one rule at a time.

**Why:** Append-only means a compromised DC01 can add backups but not delete them. Encrypting on DC01 means a compromised gw01 or Vultr account can't read them. Pinned, SHA-256-checked releases keep the tools reproducible.

**Verified:** Tested in a sandbox with restic 0.20.0 and rest-server 0.15.0: init, backup and a 5% data check succeed, `forget --prune` is refused by the append-only server, a wrong repository password returns exit 12, and another user's path is refused. 2026-12-19: gw01 and the tunnel are up [018], and its block storage volume is mounted at `/srv/backup`. 2026-12-20: rest-server running on gw01 (an unauthenticated request gets 401). fw01 allows DC01 → 172.20.98.2 on TCP 8000 only. DC01's E: is a separate 40 GB disk that vzdump skips. `Install-OffsiteBackup.ps1 -Commit` created the scheduled task, and the first run uploaded a 10 GiB snapshot, after which `restic check` found no errors. A false warning on the first run (nothing old to delete yet) was fixed in the script. AD Recycle Bin is on, and a test object was deleted and restored. 2026-12-21: restore test passed. The Catalog folder was restored from the gw01 snapshot with `restic restore 'latest:/E/WindowsImageBackup/DC01/Catalog'`, and its SHA-256 hashes matched the originals on E:.

## 021 – fw01 sends DNS upstream over TLS

**Date:** 2026-12-19

**Context:** When rwglover.com moved its DNS to Cloudflare, fw01's resolver (Unbound) answered "server failed" for it, and a restart didn't help. The upstream residential router intercepts plain DNS on port 53, even queries sent to public resolvers, and answers any rwglover.com name with its own address. Lab clients that use fw01 couldn't reach the public site.

**Decision:** Unbound on fw01 runs in forwarding mode and sends every query to Cloudflare (1.1.1.1 and 1.0.0.1, TLS hostname `cloudflare-dns.com`) over DNS over TLS on port 853. This replaces the plain upstream servers in [008]. Local answers are unchanged: host overrides for `lab.rwglover.com` and the domain override for `ad.rwglover.com` to DC01 are still answered inside the lab.

**Why:** The upstream router can't read or rewrite encrypted queries, and nobody here administers it, so its interception can't be turned off. TLS also checks that the answers really come from Cloudflare.

**Verified:** 2026-12-19: before the change, `nslookup rwglover.com` through fw01 returned "Server failed" and a query to 1.1.1.1 came back with the router's fake answer. After the change, the site loads from the lab and fw01's DNS Lookup returns Cloudflare addresses.

## 022 – Beta change portal on change-dev01 in the DMZ (planned)

**Date:** 2026-12-20

**Context:** A small change-management portal (FastAPI, SQLite, sign-in against AD over LDAPS) needs beta testers who are outside the lab. The upstream router accepts no inbound connections, and the DMZ may reach DC01 on TCP 636 only [009].

**Decision:**
- change-dev01, an Ubuntu 24.04 VM on pve01 with 2 GB of RAM, in VLAN 40 DMZ at 172.20.40.10. It is Tier 1: it holds no Tier 0 credentials, and its AD sync account can only read the two portal groups.
- The portal runs as a sandboxed systemd service listening on 127.0.0.1 only. cloudflared publishes it outbound as change-dev.rwglover.com through a Cloudflare Tunnel, with Cloudflare Access email one-time codes in front of the portal's own sign-in.
- Users sign in with their AD password, which the portal checks with an LDAP bind to DC01 over LDAPS. The connection requires a certificate that chains to RWG Root CA. The portal stores no AD passwords.
- pfSense rules for change-dev01, everything else blocked:
  - fw01 (172.20.40.1): DNS (TCP/UDP 53) and NTP (UDP 123).
  - DC01 (172.20.20.10): TCP 636 only, the path [009] already allows.
  - Internet: TCP 80 and 443, and TCP and UDP 7844 for the tunnel (cloudflared prefers QUIC on UDP).
  - Nothing to the Management LAN or the rest of SERVERS, ops01 and CA01 included.
- DNS comes from fw01, which forwards ad.rwglover.com to DC01 and everything else to Cloudflare over TLS [021]. The tunnel's DNS record is added in the rwglover.com Cloudflare zone. The Microsoft 365 mail records are left alone.
- change-dev01 joins the nightly 02:00 backup job once `backup1` exists [017], because the portal's SQLite database lives on it.

**Why:** The tunnel is outbound only, so beta testers can reach the portal without inbound ports on the upstream router, and Cloudflare Access stops strangers before they reach the portal's own sign-in. The DMZ keeps its one path into the lab, TCP 636 to DC01, so a compromised portal can bind to LDAPS but reach nothing else inside. Trade-off: Cloudflare terminates TLS for the public name, so it can see the traffic between the browser and the tunnel.

**Verified:** Not built. Pending: the VM, the pfSense rules, the tunnel and the Access app, then a `systemd-analyze security` score of 2.0 or lower for the portal service.

## 023 – RWGCMD01 moves to the ThinkPad; no separate AGENT01

**Date:** 2026-12-21

**Context:** RWGCMD01 was the old Dell XPS [014], and AGENT01, the ThinkPad jump host, was meant to be rebuilt as a VM. Running two admin workstations, plus a VM that has to earn its memory on pve01, was more than the lab needed. The ThinkPad (16 GB RAM, two NVMe drives) is the better machine.

**Decision:**
- The ThinkPad becomes RWGCMD01: Windows 11 Pro, standalone (workgroup), wired to the Management LAN with the DHCP static mapping at 172.20.10.20, Tailscale for off-site Remote Desktop as in [014].
- It takes on AGENT01's role too: it runs automation, including an AI assistant, with key-based SSH and no domain passwords cached. No AGENT01 VM is built, and the `agent01` SSH alias is removed from `scripts/Initialize-RWGCMD01.ps1`.
- The Dell XPS leaves the lab's host list. What happens to it is still open.

**Why:** One management workstation is simpler to keep patched and audit, and it saves pve01 the memory of another VM. Trade-off: automation and day-to-day admin now share one machine, so a compromise of RWGCMD01 reaches both. Until MGMT01 exists it is treated as Tier 0. Its SSH key reached DC01 and CA01 [015] until 2026-12-22 [032].

**Verified:** 2026-12-21: hostname RWGCMD01, Lenovo ThinkPad, 16 GB, Windows 11 Pro, in WORKGROUP. Ethernet has 172.20.10.20 from the static mapping, Wi-Fi is disconnected, and Tailscale is up. Pending: confirm the SSH key and the dc01 and ca01 aliases [015] are on the ThinkPad, and that the old XPS no longer holds that key.

## 024 – MGMT01, the Tier 0 management VM

**Date:** 2026-12-30

**Context:** Tier 0 work needs a machine of its own. The graphical AD, Group Policy, DNS and CA consoles can't run on the Server Core hosts, and RWGCMD01 is not domain-joined, is reachable from off-site and runs automation [014, 023]. Plan: [plans/mgmt01.md](../plans/mgmt01.md).

**Decision:**
- MGMT01 is VM 104 on pve01: 2 vCPU, 4 GB RAM, 64 GB on `local-lvm`, UEFI with vTPM, VirtIO disk and network, on VLAN 20 at 172.20.20.12 with DC01 as DNS. `scripts/New-MGMT01-VM.sh` builds the same layout.
- Windows Server 2025 Standard Evaluation with Desktop Experience. The plan said Datacenter; Standard has everything this role needs.
- Joined to ad.rwglover.com in the new OU `RWG/Computers/Tier0`, which gives the coming logon restrictions one place to target.
- RSAT for AD DS, Group Policy, DNS and AD CS goes here, not on a workstation [014].
- Access is through the Proxmox console only. Remote Desktop is to stay off, and this build adds no firewall rules.

**Why:** RDP from RWGCMD01 would need Kerberos from the Management LAN to DC01, because Protected Users blocks the NTLM fallback [011]. Trade-off: the Proxmox console is opened from RWGCMD01, so Tier 0 passwords are still typed on that keyboard, and whoever controls pve01 controls MGMT01. RWGCMD01 therefore stays treated as Tier 0 [023] for now.

**Verified:** 2026-12-30: `qm config 104` matches the plan and the QEMU guest agent answers. The name, address, time zone and all four RSAT features are in place. After the join, `Test-ComputerSecureChannel` returns True. Signed in at the console as t0-rglover, `Get-ADComputer` shows MGMT01 in `OU=Tier0,OU=Computers,OU=RWG`, `Get-GPO -All` lists the policies, `Get-DnsServerZone -ComputerName DC01` lists the zones, and `certutil -pingadmin` reaches the issuing CA on CA01. 2026-12-31: Remote Desktop is off and Windows Update works. Access changed in [033], which also covers the SSH key, the fw01 rules and the block on RWGCMD01. Pending: tier logon restrictions, and the nightly backup of VM 104 once `backup1` exists [017].

## 025 – Monitoring server: Zabbix 8.0 LTS on mon01

**Date:** 2026-12-21

**Context:** Roadmap Phase 3 ("See") needs one place that polls the lab, takes SNMP from fw01 and pve01, and feeds Grafana dashboards for uptime, bandwidth and disk. The choice was LibreNMS or Zabbix. pve01 has about 12 GB of RAM free, and Wazuh's 8 GB [019] waits for the 32 GB upgrade.

**Decision:**
- Zabbix 8.0 LTS (released 5 November 2026, full support to November 2029) with PostgreSQL, on mon01: an unprivileged Debian 13 LXC on pve01 (container 111, 2 vCPU, 3 GB RAM, 24 GB on local-lvm) on the Management LAN at 172.20.10.31.
- Caddy terminates TLS for https://mon01.lab.rwglover.com with a CA01 Web Server certificate, like ops01 [016]. Zabbix's nginx (8080), server and agent 2 listen on 127.0.0.1 only. The path /grafana/ is kept for Grafana on 127.0.0.1:3000 in the same container (Phase 3 item 4).
- Read-only credentials only: pve01 is polled through the Proxmox API with its own token, `zabbix@pve!monitor`, role PVEAuditor (not the portal's token). SNMP uses one read-only SNMPv3 user [026]. Grafana reads Zabbix through an API token for a user whose role allows `*.get` methods only and has no web UI access. Zabbix 8.0 turns API access off by default, so only that role gets it.
- The lab root and issuing CA are added to mon01's trust store, because Zabbix 8.0 templates check HTTPS certificates.
- First hosts: mon01 itself (Zabbix agent 2), pve01 (Proxmox VE by HTTP), fw01 (ICMP now, SNMP once decision 026 is in place), the GS308E switch (ICMP only; it has no SNMP), DC01 (ICMP and TCP 389) and CA01 (ICMP and TCP 80). The TCP checks catch a paused VM, which the Proxmox API still reports as running.
- No Zabbix agent on DC01, CA01 or any other Tier 0 host in this decision. An agent there would make mon01 part of Tier 0, so that needs its own entry.
- Last step, once mon01 is stable: the ops portal [016] moves from ops01 onto mon01 and ops01 (container 110) is removed. The portal keeps its name https://ops01.lab.rwglover.com (the DNS override points at 172.20.10.31), its certificate, its basic auth and its own token, and listens on 127.0.0.1:8000 behind mon01's Caddy.
- mon01 joins the nightly backup job once `backup1` exists [017].

**Why:** Grafana reads Zabbix directly through the maintained Zabbix plugin (6.13.0 is tested against Zabbix 8.0), while LibreNMS keeps graphs in RRD files and would need an InfluxDB or Prometheus export, costing more RAM. Zabbix also has a Proxmox API template and Windows agents for later. 8.0 rather than 7.0 because this is a fresh install and 8.0 is supported two years longer. On the Management LAN mon01 reaches fw01 and pve01 without new rules, and nothing in the DMZ gains a path in [009]. Trade-off: one LXC holds Zabbix, PostgreSQL, Grafana and later the portal, so losing it loses all of them until a restore, and it holds both read-only Proxmox tokens. Merging saves a container to patch and back up, and the portal stays read-only, so the trade was accepted (2026-12-21).

**Verified:** 2026-12-21: mon01 built (container 111, Zabbix 8.0.0, PostgreSQL 17). nginx, server and agent listen on 127.0.0.1 only. https://mon01.lab.rwglover.com opens from RWGCMD01 with a CA01 certificate (RequestId 13); the temporary SERVERS → mon01 TCP 8000 rule for the CSR pull was deleted. A `host.get` call with the Grafana API token returned hosts. pve01 is polled with `zabbix@pve!monitor` (Audit privileges only), and discovery found the node and VMs 101–104. 2026-12-22: fw01, the GS308E, DC01 and CA01 added. fw01, the switch and DC01 answer ICMP; CA01's Windows Firewall drops ICMP, so CA01 has only its TCP 80 check (not opened on CA01, which is Tier 0). DC01 TCP 389 and CA01 TCP 80 pass with no new fw01 rules, so the MON01 rules in the runbook weren't needed. High triggers `DC01 LDAP 389 down` and `CA01 HTTP 80 down` added. Pause test: with CA01 suspended (`qm suspend 102`), Proxmox still reported it as running and Zabbix raised `CA01 HTTP 80 down` within a minute. 2026-12-29: the ops portal moved to mon01 (runbook Part 9). It listens on 127.0.0.1:8000 as its own user, which can't read the syslog copies [027]. Caddy answers 401 without a login, all portal checks are green after the DNS override changed to 172.20.10.31, and they stayed green with ops01 powered off. The planned Caddy block turned out not to be in mon01's live file, so it was added by hand. Pending: destroy ops01 (container 110) after a week without problems, about 2027-01-05, and mon01 in the nightly backup job once `backup1` exists. Steps: [runbooks/mon01-zabbix.md](runbooks/mon01-zabbix.md).

## 026 – SNMPv3 on fw01; no SNMP on pve01, ping only for the switch

**Date:** 2026-12-21

**Context:** Phase 3 of the roadmap needs fw01, pve01 and the switch polled by the monitoring server, mon01 (Zabbix, 172.20.10.31) [025]. pfSense's built-in SNMP service (`bsnmpd`) supports only v1 and v2c, which send a plain-text community. The Netgear GS308E is a "Plus" switch and has no SNMP agent at all.

**Decision:**
- fw01 runs the NET-SNMP package with SNMPv3 only, bound to the LAN address (172.20.10.1) on UDP 161. The built-in SNMP service stays off. A LAN rule passes UDP 161 to the firewall from alias `MON01` only.
- pve01 needs no SNMP: mon01 already reads it through the Proxmox API with a read-only token [025]. If per-interface counters are wanted later, it runs Debian `snmpd` with SNMPv3 only, bound to 172.20.10.10 (optional runbook part). On 2026-12-22 the choice was to skip it.
- One read-only user, `monitor`, at authPriv (SHA, AES-128). No v1 or v2c communities anywhere. The passwords live in the password manager and on the devices only, never in Git.
- The switch is monitored by ICMP ping only. Per-VLAN bandwidth comes from fw01's interface counters, which see everything that crosses the trunk.
- No SNMP traps. Events go through syslog.
- Steps: [runbooks/snmp.md](runbooks/snmp.md).

**Why:** v3 authPriv keeps a sniffed poll from giving away a reusable secret or the device data. A read-only user fits rule 2. Not adding an agent to pve01 keeps one less listening service on the hypervisor. Binding to the Management LAN keeps the agent off WAN, the VLANs and the tunnels, and mon01 sits on the same subnet, so no inter-VLAN path is opened. Trade-off: the switch gives no per-port counters or errors. Replacing it with an SNMP-capable switch (such as the GS308T line) would need its own decision.

- Fixes found while building it: the package's default `manager` user (read/write, no authentication required) was deleted. The fw01 host in Zabbix needed an SNMP interface added next to its placeholder Agent interface. The template's "DHCP server is not running" trigger is disabled on fw01 only, because pfSense now runs Kea and the template looks for ISC `dhcpd`.

**Verified:** 2026-12-22: from mon01, an SNMPv3 authPriv `snmpget` returned sysName `fw01.lab.rwglover.com` and `snmpwalk` listed 11 interfaces (`re0`, `re0.20`, `re0.30`, `re0.40`, `re1`, `tun_wg0`, `tun_wg1` and system interfaces). A v2c query with community `public` timed out. Zabbix polls fw01 with `PFSense by SNMP`. `net-snmpd` is running and the LAN rule `mon01 SNMP poll to fw01 (decision 026)` is in place.

**Update 2026-12-30:** On 2026-12-28 fw01's SNMP items stopped for over an hour and no alert fired [031]. The template's own trigger, "PFSense: No SNMP data collection" (Warning), fires only when Zabbix marks SNMP as unavailable for 5 minutes, which probably didn't happen that night. The fw01 host now also has a High trigger, `fw01 SNMP data stopped`: `nodata(/fw01/pfsense.state.table.count,10m)=1`. It fires when values stop arriving, whatever the reason. Tested the same day by stopping `net-snmpd` on fw01 for about 10 minutes: the alert appeared in the Zabbix problem history, and SNMP was available again after the restart. That test covers an agent that is down, not a repeat of the 2026-12-28 decryption error.

## 027 – Central syslog on mon01

**Date:** 2026-12-21

**Context:** fw01, DC01 and DC02 each keep their logs to themselves, so a failed login, a lockout or a replication error is only seen by someone who signs in to that box. Wazuh [019] would collect everything, but it needs 8 GB of RAM that pve01 doesn't have yet. mon01, the Zabbix server [025], is the one monitoring host.

**Decision:**
- rsyslog on mon01 (172.20.10.31) receives syslog and writes one file per host per day under `/var/log/remote/`, kept 30 days. It accepts fw01 (172.20.10.1) on UDP 514 and DC01 (172.20.20.10) and DC02 (172.31.20.4) on TCP 514, and drops every other source.
- fw01 uses pfSense's built-in remote logging (UDP only), from its LAN address, in RFC 5424 format.
- DC01 and DC02 run Fluent Bit (pinned release, SHA-256 checked, disk buffer capped at 256 MB) as a LocalSystem service, installed by `scripts/Install-SyslogForwarder.ps1`. It sends selected Security events (failed logons, lockouts, account and group changes, audit policy changes, a cleared log, DSRM password set) and Critical, Error and Warning events from System, Application, Directory Service, DNS Server and DFS Replication.
- New fw01 rules: SERVERS DC01 → mon01 TCP 514, and VULTR (tun_wg1) DC02 → mon01 TCP 514. gw01 doesn't change.
- Zabbix log items on mon01 alert on lockouts, a cleared audit log, audit policy changes and failed fw01 web logins.
- Plan and steps: [plans/central-syslog.md](../plans/central-syslog.md). Configuration: `monitoring/syslog/`.

**Why:** It reuses mon01, so nothing new has to earn its memory, and plain files work with grep and with Zabbix. Syslog is push-only: the DCs open the connection and mon01 gets no way into them. Trade-offs: mon01 is not made Tier 0, although whoever controls it could delete or change the copies of Tier 0 audit events and silence their alerts; that is an exception to the rule in [019], accepted on 2026-12-23 because the originals stay on the DCs and mon01 is administered only from RWGCMD01, itself treated as Tier 0 until MGMT01 exists [023]. Fluent Bit is third-party code running as SYSTEM on Tier 0 hosts, accepted with a pinned hash (the zip is downloaded and checked on RWGCMD01; the DCs download nothing) and replaced by the Wazuh agent when [019] is built. DC01's and fw01's logs cross lab VLANs in clear text (DC02's go through the WireGuard tunnel); syslog over TLS with a CA01 certificate is a later step. 4624 logon successes are left out to keep the volume down.

**Verified:** In a sandbox first: `rsyslogd -N1` accepted the configuration, and test UDP and TCP (octet-counted) messages landed in the per-host file with group `zabbix` and mode 0640; a TCP sender outside `$AllowedSender` was refused. 2026-12-23: rsyslog on mon01 listens on UDP and TCP 514. fw01's remote logging is on, and its lines (mostly blocked broadcasts from the upstream network on WAN) arrive in `/var/log/remote/fw01/`. The fw01 rules are in place, and `Test-NetConnection 172.20.10.31 -Port 514` from DC01 succeeded. Fluent Bit 5.2.2 (zip hash checked on RWGCMD01) installed on DC01 with `Install-SyslogForwarder.ps1 -Commit`. A test Application event 999 and a deliberate failed logon (4625, for a user that doesn't exist) each arrived as one line. 2026-12-24: the same on DC02, with the files copied from DC01 over SMB. Zabbix log items and triggers on mon01: one per DC for events 1102, 4719, 4740 and 4794 (High), and one for failed fw01 web logins (Warning), each using `count(...,10m)>0` so they clear on their own. A wrong-password sign-in to fw01 raised `fw01 failed web login`. The DC triggers have not fired yet, because none of those events has happened; a lockout test needs a throwaway account.

## 028 – Off-site backup of RWGCMD01 and the GitHub repos

**Date:** 2026-12-28

**Context:** Backups so far cover DC01 only [020], with the VMs waiting for a backup disk [017]. RWGCMD01 [023] has no backup, and the repositories exist only on GitHub and in local clones, so a lost account or a bad force-push could take them.

**Decision:**
- RWGCMD01 sends a daily restic backup (12:30, or at the next chance if it was off) to rest-server on gw01, over the same append-only path as DC01 [020]. It has its own login (`rwgcmd01`), its own repository and its own repository password, and `--private-repos` keeps the two machines out of each other's data.
- It covers Documents, Desktop, `.ssh`, `C:\Admin` and `D:\repos`. Files over 500 MB, disk images and rebuildable folders (`node_modules`, `.venv`) are left out, because gw01's volume is only 40 GB.
- The same job keeps a full mirror of the three GitHub repositories, read with a fine-grained token that has Contents: Read-only on those repositories only.
- `scripts/Install-WorkstationBackup.ps1` sets it up (dry run by default). `scripts/Backup-WorkstationOffsite.ps1` runs as SYSTEM. Secrets sit in `C:\Tools\restic`, readable by SYSTEM and Administrators only.
- fw01 keeps its own backups with pfSense's Auto Config Backup: encrypted on fw01, sent to Netgate after every configuration change. The device key and the encryption password are in the password manager.
- No backup on purpose: DC02 is rebuilt and re-promoted [018], and gw01 is rebuilt from `cloud/gw01/`.

**Why:** It reuses the server, the tool and the append-only rule that [020] already proved, so there is nothing new to run. A mirror alone would copy a bad force-push. The restic snapshots behind it keep the older history. Trade-off: RWGCMD01's SSH key [015] is now also stored on gw01, encrypted with a password gw01 never sees, and gw01 is Tier 0 already.

**Verified:** 2026-12-28: fw01's first Auto Config Backup is listed on its Restore tab. The backup script ran in a Linux sandbox with restic 0.20.0 and rest-server 0.15.0 (without VSS, and with a local Git server standing in for GitHub): backup, 5% check, restore, and a clone from the restored mirror all worked. A missing repository or folder gave a warning, and a missing restic repository gave a failure. Then on RWGCMD01, with the scheduled task: the first run finished with event 1000, and a restore of `C:\Admin` and the homelab mirror from gw01 passed. D: is a BitLocker data drive, so it needs auto-unlock, or `D:\repos` is skipped with a warning after a restart.

## 029 – Off-site backup of the issuing CA

**Date:** 2026-12-28

**Context:** CA01 holds the issuing CA's key and database, and its only backup is one old image on the same disk as the VM [017]. A full VM image doesn't fit on gw01's 40 GB volume, and waiting for the backup disk leaves the key with no second copy.

**Decision:**
- CA01 exports what a rebuild needs every night at 04:00: the CA database, the certificate and key (`.p12`), the CertSvc registry configuration, the published template list, `CAPolicy.inf` and `C:\PKI`. restic sends it to rest-server on gw01 over the same append-only path as DC01 [020], with its own login (`ca01`), repository and password.
- The export sits in a folder only SYSTEM and Administrators can read, and is deleted as soon as the upload ends, whether it worked or not.
- The `.p12` password is the restic repository password, so there is one secret to keep.
- CA01 downloads nothing. `restic.exe` is copied from RWGCMD01 and its SHA-256 is checked before it is installed.
- New fw01 rule on SERVERS: CA01 → gw01 (172.20.98.2) on TCP 8000 only.
- `scripts/Install-CABackup.ps1` sets it up (dry run by default). `scripts/Backup-CAOffsite.ps1` runs as SYSTEM. The nightly VM image of CA01 [017] still comes with the backup disk.

**Why:** The key and database are small and are the part that can't be recreated. With them, the same CA can be rebuilt on a new server and every certificate it issued stays valid. Trade-off: the issuing CA's key now also exists off-site, encrypted twice with a password that gw01 never sees. gw01 is Tier 0 already, and if the key were ever exposed, the offline root can revoke this CA and sign a new one.

**Verified:** In a Linux sandbox with the CA cmdlets replaced by stand-ins: upload, 5% check, staging cleanup after success and after failure, and a failure when the database is missing from the export. On CA01 (2026-12-28): first run OK (event 1000), staging folder gone, Certificate Services running. The `.p12` restored from gw01 opened with its private key, and its thumbprint matched the live CA certificate. Not tested: rebuilding a CA from it.

## 030 – Backup jobs report to mon01, and Zabbix alerts on failure or silence

**Date:** 2026-12-28

**Context:** Three backup jobs run unattended [020, 028, 029]. Each writes a Windows event, but nobody reads those. Two things need an alert: a job that fails, and a job that never runs.

**Decision:** Each script ends by sending one syslog line (`id=1000`, `1001` or `1002`, and the job name) to rsyslog on mon01, TCP 514 [027].
- rsyslog also accepts CA01 and RWGCMD01, each with its own folder under `/var/log/remote`.
- `monitoring/mon01/zabbix-backup-status.yaml` is a Zabbix template linked to the mon01 host. Per machine it has one log item and two triggers: the last run failed or had warnings, and nothing reported for 26 hours (72 hours for RWGCMD01, a laptop that may be off).
- New fw01 rule on SERVERS: CA01 → `MON01` on TCP 514 only. DC01 has its rule already, and RWGCMD01 is on the same network as mon01.
- If mon01 is down, the script logs that and the backup result doesn't change.

**Why:** Push-only, as in [027]: mon01 gets no login on, or path into, a Tier 0 host or gw01. The line holds only a number and a job name, so no paths, errors or secrets leave the machine. Silence raises an alert too, so a broken sender can't hide. Trade-offs: the line is clear text on lab VLANs, and whoever controls a sender or mon01 could fake a good result, so restore tests still matter. fw01's Auto Config Backup isn't covered.

**Verified:** In a Linux sandbox: the send function from all three scripts reached rsyslog with this config, each line landed in the right folder, and the item pattern matched all of them. With nothing listening on port 514 the function returned without an error. On mon01, `rsyslogd -N1` crashed when all four TCP senders were on one `$AllowedSender` line and passed with two lines, so the config uses two. In the lab (2026-12-28 and 29): the template imported and linked to mon01, a forced failure on RWGCMD01 raised its alert, and a good run cleared it. The next scheduled runs on DC01, CA01 and RWGCMD01 all reported `id=1000`. Not tested: the silence alert.

## 031 – Grafana dashboards for uptime, bandwidth and disk on mon01

**Date:** 2026-12-28

**Context:** Roadmap Phase 3 ends with dashboards for uptime, bandwidth and disk. Zabbix on mon01 already collects the data [025, 026, 027], and decision 025 kept `/grafana/` on mon01's Caddy for this.

**Decision:**
- Grafana OSS 13 from Grafana's apt repository, in the mon01 container, listening on 127.0.0.1:3000 only. Caddy serves it at https://mon01.lab.rwglover.com/grafana/ with the existing CA01 certificate. Settings are `GF_*` variables in `/etc/default/grafana-server`. Sign-up and anonymous access are off, and the admin password lives in the password manager.
- Grafana reads Zabbix through the Zabbix plugin (alexanderzobnin-zabbix-app) with the read-only API token from 025. Grafana holds no credential for any lab host.
- Three dashboards, kept as JSON in `monitoring/grafana/` and imported by hand: Lab uptime (the home dashboard), Lab bandwidth and Lab disk.
- Liveness comes from the TCP and ICMP checks, not the Proxmox status, because Proxmox reports a paused VM as running.
- Out of scope: Windows guest disk space (needs an agent on Tier 0 hosts), DC02 and gw01 (needs a tunnel rule), per-port switch counters (the GS308E has no SNMP).
- Steps: [runbooks/grafana.md](runbooks/grafana.md).

**Why:** Grafana in the same container adds no new listener on the network and no firewall path. Read-only API access means a compromised Grafana can see monitoring data but change nothing in Zabbix or the lab. Keeping the dashboards in Git makes them reviewable and rebuildable. Trade-off: one more service in mon01, which already holds Zabbix and syslog, so losing mon01 loses the dashboards too until a restore.

**Verified:** 2026-12-28: Grafana 13.4.1 installed and listening on 127.0.0.1:3000. The Zabbix data source test returned Zabbix API 8.0.1. All three dashboards show live data. fw01's SNMP items had stopped at about 18:46 MT with "Bad parse of ASN.1 type", while a hand `snmpget` from mon01 worked. Re-entering the SNMPv3 passphrases on the Zabbix host and restarting zabbix-server fixed it. No alert fired for that gap; fixed on 2026-12-30 with a trigger on missing data [026]. Pause test: with CA01 suspended (`qm suspend 102`), the CA01 tile went red and `CA01 HTTP 80 down` (High) showed in Active problems within about a minute, while Proxmox still reported Running.

## 032 – Workstation SSH key removed from Tier 0 servers

**Date:** 2026-12-22

**Context:** Decision 015 let the management workstation's SSH key log on to DC01 and CA01 until MGMT01 existed. The workstation also runs automation [023], so waiting for MGMT01 left a tier violation open for too long. This entry was written on 2026-12-22 as 028 on a branch that never got a pull request, and was renumbered when it was added here.

**Decision:**
- The workstation key comes off DC01 and CA01 now, without waiting for MGMT01. `scripts/Set-Tier0SshKeys.ps1` lists, removes and adds administrator keys, with a dry run by default.
- Until MGMT01 is ready, Tier 0 work happens at the server's own console where possible.
- When MGMT01 is ready, a new key is generated there and added with the same script. The old key is not copied over.

**Why:** Tier 0 changes are rare, so slower access for a while costs little. Automation on the workstation can no longer log on to a Tier 0 server unattended. Trade-off: SSH with a typed Tier 0 password still works from RWGCMD01, and copying the backup scripts to CA01 on 2026-12-28 [029] used it. RWGCMD01 therefore stays treated as Tier 0 [023] until MGMT01 takes over.

**Verified:** 2026-12-22: `Set-Tier0SshKeys.ps1`, run on DC01 and CA01, lists 0 administrator keys on each. On pve01, root accepts only the host's own key. 2026-12-28: SSH from RWGCMD01 to CA01 asks for a password. 2026-12-31: DC02 checked, no workstation key there. MGMT01's key is in place and RWGCMD01 is blocked [033].

## 033 – Tier 0 servers are reached from MGMT01 only

**Date:** 2026-12-31

**Context:** MGMT01 was built with console access only [024]. Its Proxmox console can't paste, and it had no SSH key and no path to DC02 or gw01, so RWGCMD01 still had to be able to log on to Tier 0.

**Decision:**
- MGMT01 accepts SSH from pve01 (172.20.10.10) only, set in its Windows Firewall. The way in is the pve01 web shell and the `mgmt01` alias in root's SSH config there. The Proxmox console stays as the fallback. This replaces "console only" in [024]. Remote Desktop stays off.
- t0-rglover has a passphrase-protected ed25519 key made on MGMT01. It is accepted on DC01, CA01, DC02 and gw01 (as root). The workstation's key came off gw01.
- fw01, SERVERS: MGMT01 → alias `T0_CLOUD` (DC02, gw01) on TCP 22. DC02's Windows Firewall also allows SSH from MGMT01.
- fw01, LAN: RWGCMD01 → alias `T0_ALL` (DC01, CA01, MGMT01, DC02, gw01) is rejected on alias `T0_LOGON_PORTS`: SSH, Remote Desktop and WinRM.
- RWGCMD01 keeps its backup to gw01 on TCP 8000 [028] and CA01's web pages on TCP 80.
- No SSH profile or jump host on RWGCMD01 for MGMT01.

**Why:** RWGCMD01 is reachable from off-site and runs automation [014, 023], so it should hold no direct logon path to Tier 0. pve01 already controls MGMT01 as its hypervisor, so letting it in over SSH adds little. Trade-off: RWGCMD01 still manages pve01, because MGMT01 is a VM there and can't be the only way in. That leaves a path through the hypervisor, and Tier 0 passwords are still typed on RWGCMD01's keyboard, so it stays treated as Tier 0 [023]. Hardening pve01 is separate work. The fw01 block covers RWGCMD01, the usual admin machine; the WireGuard and temporary Wi-Fi rules [006, 012] are part of the coming fw01 rule review.

**Verified:** 2026-12-31: Remote Desktop is off on MGMT01 and a Windows Update search succeeds. With the new key, `ssh ... hostname` from MGMT01 answers on DC01, CA01, DC02 and gw01. DC02 lists only MGMT01's key, which closes the check left open in [032]. From RWGCMD01, TCP 22 fails to DC01, CA01, DC02 and gw01, while gw01 TCP 8000, CA01 TCP 80 and pve01 TCP 8006 still connect. Remote Desktop and WinRM are covered by the same rule but weren't tested one by one, and neither was RWGCMD01 to MGMT01. Pending: a standard way to get scripts from the repo to MGMT01, now that RWGCMD01 can't copy files to Tier 0 servers over SSH, and tier logon restrictions, tested on a domain client VM first.

## 034 – Rack console on its own Raspberry Pi

**Date:** 2026-12-31

**Context:** The new rack gets a 9 inch, 1280x720 touchscreen and a Raspberry Pi 5. Zabbix and Grafana already show everything in detail [025, 031], but both run on mon01, a container on pve01. When pve01 is down, nothing is left to say so. Grafana's panels are also drawn for a desktop, not for a small screen across a room.

**Decision:**
- A small app of our own in `console/`: the lab as a metro map, with a timetable for backups and expiry dates and a list of open problems. Further screens: capacity, a night report, security counts, the rack and subnetting drills. The map comes in 3D (three.js, kept in the repo) and flat. It runs on the Pi and is shown by Cage and Chromium with no desktop.
- The Pi (`console01`, 172.20.10.32) sits on the Management LAN. It reads Zabbix over HTTPS and also makes its own TCP checks, so it still works when mon01 or pve01 doesn't.
- It gets its own Zabbix user and token, limited to `item.get`, `history.get`, `trend.get`, `event.get` and `trigger.get`.
- Security counts come from a Zabbix template that counts lines in the logs mon01 already collects [027]. The Pi never reads the logs, so names and addresses in them stay on mon01.
- fw01 lets it reach fw01 (DNS, 443), CA01 on TCP 80 and the internet, and rejects every other private address, including all other Tier 0 access [033]. If fw01's anti-lockout rule is on, it also passes fw01's own admin ports on the LAN address.
- The app listens on 127.0.0.1 only. Nothing on the console can change the lab.
- Steps: [runbooks/rack-console.md](runbooks/rack-console.md).

**Why:** A separate machine is the only screen that can report a dead hypervisor. The token sits on a device anyone near the rack can touch, so it can only read monitoring data and can be deleted without breaking Grafana. Trade-offs: one more device to patch, and on the Management LAN it shares a segment with pve01 and mon01 that fw01 can't filter. A separate VLAN would fix that and can come with the fw01 rule review.

**Verified:** With sample data only: unit tests, and the page at 1280x720 in Chromium on Linux. Not verified: the real Pi, screen and touch, the kiosk service, the firewall rules, the log counters and live Zabbix data.
