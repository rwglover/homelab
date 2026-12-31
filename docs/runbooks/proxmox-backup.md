# Runbook: Proxmox backups and a DC01 restore test

Roadmap Phase 2 ("Protect"). Decision [017](../decisions.md).

**Done when:** a nightly job backs up DC01, CA01 and MGMT01 to a dedicated disk, ROOTCA01 has a protected copy on two disks, and a restored copy of DC01 has booted with AD running.

| Part | What | Needs | Time |
|---|---|---|---|
| 1 | Prepare the backup disk | Drive in a USB dock or NAS bay | 15 min |
| 2 | Nightly backup job | Part 1 | 10 min + first run |
| 3 | ROOTCA01 protected backup | Part 1 | 10 min |
| 4 | DC01 restore test | Any backup, even the one on `local` | 30 min |
| 5 | Monthly offline copy | Second drive | 20 min a month |

Part 4 doesn't need the new drive. You can run it today against the backup taken to `local` on 2026-12-15.

All commands run in **bash on pve01** (root shell: web UI > pve01 > Shell, or SSH) unless a step says otherwise.

## The VMs

| VMID | Name | Backed up how | Why |
|---|---|---|---|
| 101 | DC01 | Nightly, snapshot mode | Only DC. AD and lab DNS. |
| 102 | CA01 | Nightly, snapshot mode | Issuing CA database and keys. |
| 104 | MGMT01 | Nightly, snapshot mode | Tier 0 admin VM. Small, cheap to keep. |
| 103 | ROOTCA01 | Manual, stop mode, protected | Offline root. It only changes when you power it on (CRL republish before **29 May 2027**). |

> **The backup disk is Tier 0.** A DC01 backup holds `ntds.dit` (every password hash in the domain) and the CA backups hold CA private keys. vzdump files on a directory store aren't encrypted. Keep the drives somewhere physically safe and never plug them into anything except pve01.

---

## Part 1: Prepare the backup disk (15 min)

The drives are Seagate Constellation.2 1 TB, 2.5" SATA. This wipes the drive you pick.

**1.1 Plug the drive in and find it** (bash, pve01):

```bash
lsblk -o NAME,SIZE,MODEL,SERIAL,TRAN,MOUNTPOINT
```

The new drive shows `TRAN` = `usb` (dock) or `sata` (bay), about `931.5G`, model starting `ST91000`. Write down its serial. If `MODEL` shows the dock's name instead, match by size and `usb`.

**1.2 Wipe it** (web UI): pve01 > Disks > click the drive with that serial > **Wipe Disk** > Yes.

Check the serial twice. Your VM disk is the other one.

**1.3 Make it a backup store** (web UI): pve01 > Disks > **Directory** > Create: Directory.

| Field | Value |
|---|---|
| Disk | the drive from 1.1 |
| Filesystem | ext4 |
| Name | `backup1` |
| Add Storage | ticked |

This formats it, mounts it at `/mnt/pve/backup1` with a systemd mount unit, and adds the storage.

**1.4 Set what the store holds and how long it keeps backups** (bash, pve01):

```bash
pvesm set backup1 --content backup --is_mountpoint yes --prune-backups keep-daily=7,keep-weekly=4,keep-monthly=3
```

- `--content backup` keeps ISOs and templates off it.
- `--is_mountpoint yes` matters on USB: if the dock is off or unplugged, the storage goes offline instead of silently filling pve01's own disk under `/mnt/pve/backup1`.
- Retention keeps 7 daily, 4 weekly and 3 monthly backups. Three VMs at about 5 to 15 GB each is roughly 200 to 400 GB at full retention. Check real sizes after a week (Part 2.4).

**1.5 Check it** (bash, pve01):

```bash
pvesm status --storage backup1 && findmnt /mnt/pve/backup1
```

Good: status `active`, about 900 GB total, and `findmnt` prints a line for `/mnt/pve/backup1`. If `findmnt` prints nothing, stop: the disk isn't mounted.

---

## Part 2: Nightly backup job (10 min + first run)

**2.1 Check pve01's clock and time zone** (bash, pve01). The job runs on pve01's local time.

```bash
timedatectl | grep -E "Local time|Time zone"
```

If the zone is wrong: `timedatectl set-timezone America/Denver` (change it if you aren't on Mountain time).

**2.2 Create the job** (web UI): Datacenter > Backup > **Add**.

| Field | Value |
|---|---|
| Node | pve01 |
| Storage | `backup1` |
| Schedule | `02:00` |
| Selection mode | Include selected VMs |
| VMs | tick 101, 102, 104 (not 103) |
| Compression | ZSTD |
| Mode | Snapshot |
| Enable | ticked |
| Job Comment | `Nightly Tier 0 VMs` |
| Retention tab | leave empty, so the store's retention from 1.4 applies |
| Note Template | `{{guestname}} nightly` |

**2.3 Run it once now** (web UI): select the job > **Run now**. Watch the task at the bottom of the screen. Each 32 GiB VM should take a few minutes.

**2.4 Check what landed** (bash, pve01):

```bash
pvesm list backup1 && du -sh /mnt/pve/backup1/dump
```

Good: one `vzdump-qemu-101-...`, `-102-...` and `-104-...` file each, and every task ended with `TASK OK`. If one shows `TASK ERROR`, open that task's log and fix it before moving on.

**2.5 Check the job is saved** (bash, pve01):

```bash
cat /etc/pve/jobs.cfg
```

Good: a `vzdump:` block with `schedule 02:00`, `storage backup1`, `vmid 101,102,104`.

> No email alerts are set up yet. Until monitoring exists (Phase 3), look at Datacenter > Backup or the task log once a week.

---

## Part 3: ROOTCA01 protected backup (10 min)

ROOTCA01 stays powered off. A stop-mode backup of a stopped VM reads its disk without booting it.

**3.1 Confirm it is off** (bash, pve01):

```bash
qm status 103
```

Must say `status: stopped`. If it's running, shut it down from its console first.

**3.2 Back it up, protected** (bash, pve01):

```bash
vzdump 103 --storage backup1 --mode stop --compress zstd --protected 1 --notes-template "ROOTCA01 baseline 2026"
```

Protected backups are skipped by pruning and can't be deleted from the UI, CLI or API until you unprotect them.

**3.3 Check** (bash, pve01):

```bash
pvesm list backup1 --vmid 103 && qm status 103
```

Good: one `vzdump-qemu-103-...` file, and the VM is still `stopped`.

**3.4 Repeat 3.2 every time ROOTCA01 is powered on** (for example the root CRL republish before 29 May 2027). Change the note to say why, such as `"ROOTCA01 after CRL republish 2027-05"`. Also copy it to the second drive (Part 5).

---

## Part 4: DC01 restore test (30 min)

You restore DC01's backup to a **new** VM, 901, with its network cable "unplugged", boot it, check AD, then delete it. The real DC01 isn't touched.

> **Why the network must be off:** the copy has DC01's name, IP (172.20.20.10) and AD identity. On VLAN 20 it would clash with the real DC01 and could corrupt AD. Never start 901 with its link up.

**4.1 Check there is room** (bash, pve01):

```bash
free -g | grep Mem && pvesm status --storage local-lvm && qm status 901
```

Good: at least 3 GB in the `available` column, `local-lvm` active with more than 40 GB free, and `qm status 901` says the config file doesn't exist (VMID free).

**4.2 Pick the newest DC01 backup** (bash, pve01). First see what exists:

```bash
pvesm list backup1 --vmid 101; pvesm list local --vmid 101
```

The commands below expect `.vma.zst` files (zstd). If yours end in something else, change the end of the pattern to match. Use the `backup1` line once Part 2 is done. Before that, use the `local` line.

```bash
LATEST=$(ls -t /mnt/pve/backup1/dump/vzdump-qemu-101-*.vma.zst | head -1); echo "$LATEST"
```

```bash
LATEST=$(ls -t /var/lib/vz/dump/vzdump-qemu-101-*.vma.zst | head -1); echo "$LATEST"
```

Good: it prints one file path with `101` in it. If it prints an empty line, stop: no file matched. Stay in the same shell for 4.3, because `$LATEST` only lives there.

**4.3 Restore it to VM 901** (bash, pve01):

```bash
qmrestore "$LATEST" 901 --storage local-lvm --unique 1
```

`--unique 1` gives the copy new MAC addresses. qmrestore refuses to overwrite an existing VMID unless you add `--force`, so this can't hit the real 101.

**4.4 Unplug its network, rename it, and keep it from autostarting** (bash, pve01):

```bash
qm set 901 --net0 "$(qm config 901 | awk '/^net0:/{print $2}'),link_down=1" --name DC01-RESTORETEST --onboot 0
```

**4.5 Prove the link is down before you start it** (bash, pve01):

```bash
qm config 901 | grep -E "^(name|net[0-9]+|onboot):"
```

Good: `name: DC01-RESTORETEST`, `onboot: 0`, and **every** `net` line ends with `link_down=1`. DC01 has one NIC today, so expect only `net0`. If any `net` line lacks `link_down=1`, **don't start it**. Redo 4.4 for that NIC (swap `net0` for `net1` in both places).

**4.6 Start it** (bash, pve01):

```bash
qm start 901
```

**4.7 Check AD inside the copy** (PowerShell, in 901's console: pve01 > 901 > Console). Sign in with a Tier 0 domain account (t0-rglover) or the break-glass Administrator. The copy checks the password against its own AD, so whatever worked on the backup date works here. The console can't paste, so these are short. Give it 5 minutes after boot for AD to settle.

```powershell
Get-Service NTDS,DNS,Netlogon,KDC
```

```powershell
Get-SmbShare
```

```powershell
Get-ADUser -Server localhost -Filter * | measure
```

Good: all four services `Running`, the share list includes `NETLOGON` and `SYSVOL`, and the user count matches roughly what you expect. Errors about no network or DNS forwarders are normal here, because the link is down.

If `SYSVOL` or `NETLOGON` is missing, don't call it a fail yet. The backups are crash-consistent, so DFSR may have seen a dirty shutdown. Check for event 2213:

```powershell
Get-WinEvent -LogName "DFS Replication" -MaxEvents 20 | ft Id,Message -Wrap
```

Event 2213 means the database is fine and DFSR is waiting to be told to resume. On a lone, isolated copy that is an expected side effect of the backup method, so record it as "pass, with DFSR 2213" and move on.

**4.8 Write the result down**: date, which backup file, and pass or fail. That goes in decision 017's **Verified** line.

**4.9 Delete the copy** (bash, pve01). The check refuses to run unless VM 901 really is the test copy.

```bash
[ "$(qm config 901 | awk '/^name:/{print $2}')" = "DC01-RESTORETEST" ] && qm stop 901 && qm destroy 901 --purge 1 --destroy-unreferenced-disks 1 && echo "901 removed"
```

Good: it prints `901 removed`, and `qm list` no longer shows 901.

**Repeat Part 4 every 3 months**, and after any big AD change.

> **DC02 on Vultr now replicates with DC01** [018](../decisions.md), so a DC01 image restore is no longer a harmless test of a lone DC. Restoring an old image of a DC that has replication partners can cause a USN rollback. Keep the link down for tests, and recover a broken DC by rebuilding it and letting it replicate from DC02, not by rolling back the image.

---

## Part 5: Monthly offline copy (20 min a month)

The 3-2-1 rule: three copies, two disks, one disconnected. Drive 2 is a separate monthly backup that lives unplugged.

**5.1 First time only:** do Part 1 for drive 2 with the name `backup2`, using the same 1.4 command with `backup2` in place of `backup1`.

**5.2 Each month: plug drive 2 in and enable it** (bash, pve01):

```bash
systemctl start mnt-pve-backup2.mount && pvesm set backup2 --disable 0 && pvesm status --storage backup2
```

Good: `active`.

**5.3 Back everything up to it** (bash, pve01):

```bash
vzdump 101 102 104 --storage backup2 --mode snapshot --compress zstd --notes-template "{{guestname}} monthly offline"
```

```bash
vzdump 103 --storage backup2 --mode stop --compress zstd --protected 1 --notes-template "ROOTCA01 offline copy"
```

You only need the second command if ROOTCA01 changed since the last offline copy, or if drive 2 has no 103 backup yet.

**5.4 Disable, unmount and unplug** (bash, pve01):

```bash
pvesm set backup2 --disable 1 && systemctl stop mnt-pve-backup2.mount && echo "safe to unplug"
```

Unplug only after it prints `safe to unplug`. Store the drive away from pve01.

---

## Cleanup after the first good nightly run

The 2026-12-15 interim backups of 101 and 102 on `local` sit on the same disk as the VMs. Once Part 2.4 passes, delete them in the web UI: pve01 > local > Backups > select > Remove.

## Later

- **QEMU guest agent** on DC01 and CA01 (MGMT01 has it [024]), so snapshot backups freeze the file system through VSS. Today their backups are crash-consistent, which AD and the CA database survive, but VSS is cleaner. Check with `qm config 101 | grep agent`.
- **Alerts:** a failed backup should show up in monitoring (Phase 3) or the ops portal.
- **Off-site AD backups:** covered by decision [020](../decisions.md) and `cloud/gw01/README.md`, not this runbook.
- **Proxmox Backup Server** if a NAS arrives: deduplication and client-side encryption. A bigger change, so it gets its own decision.
