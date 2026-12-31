# Plan: MGMT01, the Tier 0 management VM

Roadmap item: *Tier logon restrictions and a Tier 0 management VM*. This plan covers the VM only. Logon restrictions (step 3) and moving the Tier 0 SSH key off RWGCMD01 (step 4, see decision 015; done since, [032, 033]) are separate plans.

## Target

| Setting | Value |
|---|---|
| Proxmox VM | 104 `MGMT01` on pve01. Same layout as DC01 (101): q35, OVMF with an EFI disk, TPM 2.0, VirtIO SCSI with iothread and discard, VirtIO network on `vmbr0` with tag 20, Proxmox firewall on, `ostype win11` |
| Size | 2 vCPU, 4 GB RAM, 64 GB disk on `local-lvm` |
| OS | Windows Server 2025 Datacenter Evaluation, Desktop Experience (`SERVER25_EVAL_x64FRE_en-us.iso`), VirtIO drivers from `virtio-win.iso` |
| Network | 172.20.20.12/24, gateway 172.20.20.1, DNS 172.20.20.10 (DC01) |
| Domain | `ad.rwglover.com`, computer object in the new `OU=Tier0,OU=Computers,OU=RWG` |
| Tools | RSAT: AD DS and AD LDS tools, Group Policy Management, DNS, AD CS. OpenSSH client (built in). QEMU guest agent |
| Access | Proxmox web console only. No RDP. Since 2026-12-31 also SSH from pve01 [033] |

## Phases

### Phase 1: Repo scripts
Verified when: both scripts run clean in dry-run mode and the OU exists on DC01.
Files to touch: `scripts/New-OUStructure.ps1`, `scripts/New-MGMT01-VM.sh`

#### Step 1.1: Add the Tier 0 computers OU (Size: XS)
- Acceptance criteria: `RWG/Computers/Tier0` is in the OU list. A dry run on DC01 shows exactly one OU to create, and `-Commit` creates it.
- Verification command: on DC01, `.\New-OUStructure.ps1` (dry run), then `-Commit`, then `Get-ADOrganizationalUnit -Identity 'OU=Tier0,OU=Computers,OU=RWG,DC=ad,DC=rwglover,DC=com'`
- Files likely touched: `scripts/New-OUStructure.ps1`
- Test seams: the script's own dry run
- Blocked by: none

#### Step 1.2: VM creation script (Size: S)
- Acceptance criteria: `scripts/New-MGMT01-VM.sh` prints the `qm` commands by default and runs them only with `--commit`. It refuses to run if VMID 104 or the name MGMT01 already exists, or if either ISO is missing. The VM is left powered off.
- Verification command: `bash -n scripts/New-MGMT01-VM.sh` locally. On pve01, run the dry run, then `--commit`, then `qm config 104`, and compare it with `qm config 101`.
- Files likely touched: `scripts/New-MGMT01-VM.sh`
- Test seams: dry-run output, `qm config`
- Blocked by: none

### Phase 2: Windows install (manual, through the Proxmox console)
Verified when: MGMT01 boots to the Server 2025 desktop and `qm agent 104 ping` succeeds on pve01.
Files to touch: none. Steps go in the decision entry.

#### Step 2.1: Install the OS (Size: S)
- Acceptance criteria: Desktop Experience is installed on the VirtIO disk, with the storage driver loaded from `virtio-win.iso` (`vioscsi\2k25\amd64`, or `2k22` if the ISO has no 2025 folder). The local Administrator password is in the password manager. `virtio-win-guest-tools.exe` is installed, which adds the network driver and the QEMU guest agent.
- Verification command: on pve01, `qm agent 104 ping && qm agent 104 network-get-interfaces`
- Files likely touched: none
- Test seams: guest agent response
- Blocked by: 1.2

### Phase 3: Configure and join
Verified when: t0-rglover signs in at the MGMT01 console and the AD, GPO, DNS and CA consoles connect.
Files to touch: `scripts/Initialize-MGMT01.ps1`

#### Step 3.1: Setup script for network, name and tools (Size: S)
- Acceptance criteria: dry run by default, `-Commit` to apply, CSV log in `C:\Temp`, in the style of `Install-DC.ps1`. It sets the static IP, gateway, DNS and time zone (Mountain Standard Time, as on every lab server [010]). It renames the machine to MGMT01, installs the RSAT features and checks the OpenSSH client is present. It's safe to rerun, and it stops before the domain join if DNS can't resolve `ad.rwglover.com`.
- Verification command: on MGMT01, `.\Initialize-MGMT01.ps1` (dry run), then `-Commit`, then `Resolve-DnsName ad.rwglover.com` and `Get-WindowsFeature RSAT-AD-Tools,GPMC,RSAT-DNS-Server,RSAT-ADCS`
- Files likely touched: `scripts/Initialize-MGMT01.ps1`
- Test seams: dry run, then `Get-WindowsFeature`
- Blocked by: 2.1

#### Step 3.2: Domain join into the Tier 0 OU (Size: XS)
- Acceptance criteria: the same script's `-Join` switch runs `Add-Computer -DomainName ad.rwglover.com -OUPath 'OU=Tier0,OU=Computers,OU=RWG,DC=ad,DC=rwglover,DC=com'` with t0-rglover credentials typed at the MGMT01 console. After the reboot, t0-rglover signs in at the console.
- Verification command: on MGMT01, `Test-ComputerSecureChannel` returns True, `(Get-ADComputer MGMT01).DistinguishedName` shows the Tier0 OU, and `Get-ADDomain` and `Get-GPO -All` both return results
- Files likely touched: `scripts/Initialize-MGMT01.ps1`
- Test seams: AD cmdlets run from MGMT01
- Blocked by: 1.1, 3.1

### Phase 4: Document
Verified when: the pull request shows decision 024 and the README, architecture and diagram changes, with the plan Progress table filled in.
Files to touch: `docs/decisions.md`, `README.md`, `docs/architecture.md`, `docs/network-diagram.md`, `plans/mgmt01.md`

#### Step 4.1: Decision 024 and doc updates (Size: S)
- Acceptance criteria: decision 024 records the build, the console-only access choice and the verification results. MGMT01 is no longer marked *(planned)* in the README hosts table or the network diagram. The roadmap item is split: the VM is ticked, and logon restrictions stay open.
- Verification command: `git diff --stat main` lists only those files
- Files likely touched: as above
- Test seams: review in the pull request
- Blocked by: 3.2

## Decision log
| Decision | Chosen option | Why |
| --- | --- | --- |
| Edition | Desktop Experience | MGMT01 exists to run the graphical admin consoles, which Core can't run locally |
| Access path | Proxmox console only | RDP from RWGCMD01 would need Kerberos from the Management LAN to DC01, because Protected Users blocks the NTLM fallback [011], and it would send Tier 0 credentials from a non-Tier 0 machine. Revisit after step 3 |
| Computer OU | New `RWG/Computers/Tier0` | Gives step 3's restrictions one place to target. DC01 stays in Domain Controllers, and CA01 can move there later |
| Address and size | 172.20.20.12, 2 vCPU, 4 GB, 64 GB | Next free server address. 4 GB because Desktop Experience is tight on 2 GB. The host has about 16 GB available |
| VM layout | Copy DC01 (101) | Proven on this host, and the TPM keeps Credential Guard available for later |
| AGENT01 | Not planned for | No AGENT01 VM will be built; RWGCMD01 took over its role [023], so no capacity is held back for it |

## Not yet specified
- Phase 2: whether `virtio-win.iso` has a `2k25` driver folder. It's checked during the install, with `2k22` as the fallback.
- Phase 3: whether VLAN 20 reaches the internet for Windows Update. If it doesn't, the VM stays on its install-media patch level and this goes in decision 024 as a follow-up.
- Phase 3: whether the Proxmox firewall has rules on VM NICs that would block MGMT01 → DC01. DC01 and CA01 already talk on the same VLAN with `firewall=1`, so this is expected to be fine. It gets checked by the DNS test in step 3.1.

## Always / Never
- Always: dry run before `-Commit` or `--commit`. Type Tier 0 credentials only at the MGMT01 or DC01 console, or over the existing SSH session. Keep passwords, keys and MAC addresses out of the repo.
- Never in this plan: RDP or firewall rule changes, logon restrictions or silos, moving the SSH key, AGENT01, Terraform or Ansible, installing RSAT anywhere other than MGMT01.

## Progress
| Phase | Status |
| --- | --- |
| 1. Repo scripts | Done |
| 2. Windows install | Done (Standard Evaluation instead of Datacenter) |
| 3. Configure and join | Done 2026-12-30 |
| 4. Document | Done, decision 024 |
