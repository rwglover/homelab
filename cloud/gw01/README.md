# gw01: Vultr gateway and off-site backup target

gw01 is a small Debian VPS in Vultr. It ends the WireGuard tunnel from fw01, routes the lab to DC02 on the Vultr VPC, and stores DC01's encrypted system-state backups in an append-only restic repository. See decision 020 in `docs/decisions.md`.

Status (2026-12-19): gw01 is built, the tunnel from fw01 is up, `nftables.conf` is live and the block storage volume is mounted at `/srv/backup` (Order steps 1 to 3). rest-server and the DC01 backup job (steps 4 to 7) have run since 2026-12-20 [020].

| File | Goes to | What it does |
|---|---|---|
| `wg0.conf.example` | `/etc/wireguard/wg0.conf` | Tunnel to fw01 (172.20.98.2). fw01 dials out, so its peer has no Endpoint. |
| `nftables.conf` | `/etc/nftables.conf` | Drops everything inbound except WireGuard; SSH and rest-server only through wg0; NAT for the VPC. SSH is for MGMT01: fw01 passes it and rejects RWGCMD01 [033]. |
| `rest-server.service` | `/etc/systemd/system/` | rest-server 0.15.0, `--append-only --private-repos`, listening on 172.20.98.2:8000 only. |
| `setup-rest-server.sh` | run on gw01 | Installs rest-server (SHA-256 checked), its service account, the `dc01` login and the unit. |

## Order

1. Tunnel up: `wg show` on gw01 shows a recent handshake from fw01.
2. Firewall: edit the three `define` lines in `nftables.conf`, then (bash, as root) `nft -c -f /etc/nftables.conf && systemctl enable --now nftables`.
3. Block storage mounted at `/srv/backup` (Session 3, step 1 of the plan).
4. On gw01 (bash, as root): `./setup-rest-server.sh`. It asks you to choose the password for user `dc01`.
5. On fw01: pass DC01 (172.20.20.10) to 172.20.98.2 on TCP 8000.
6. On DC01 (PowerShell as t0): `scripts\Install-OffsiteBackup.ps1` for a dry run, then `-Commit`. It asks for the `dc01` password from step 4 and shows the repository password once. Save that in your password manager.
7. On DC01: `Start-ScheduledTask -TaskName 'RWG Offsite Backup'`, then read the newest log in `C:\Tools\restic\logs`.

## Add another machine (decisions 028, 029)

Each machine gets its own login, and `--private-repos` limits it to its own folder. On gw01 (bash, as root), and choose a password when asked:

```bash
htpasswd -B /srv/backup/.htpasswd rwgcmd01
```

rest-server picks up the new login within about 30 seconds, with no restart. Then on RWGCMD01 (PowerShell as administrator, from your own account): `scripts\Install-WorkstationBackup.ps1` for a dry run, then `-Commit`.

For CA01, use the login `ca01`, add the fw01 rule from decision 029, then run `scripts\Install-CABackup.ps1` on CA01 with `restic.exe` and `Backup-CAOffsite.ps1` next to it.

## Why append-only

DC01 can add snapshots but can't delete or rewrite them. If DC01 is compromised, the attacker gets the rest-server login but still can't wipe the off-site copies. The repository password never sits on gw01, so whoever gets into gw01 can't read the backups either.

## Pruning (monthly, on gw01)

Pruning has to run on gw01 itself, because the network path is append-only. Install restic on gw01 first (`apt install restic`). Then run this as root, in bash, and type the repository password when asked. Don't store it on gw01.

```bash
runuser -u rest-server -- restic -r /srv/backup/dc01 --no-cache forget --tag systemstate --keep-daily 14 --keep-weekly 8 --keep-monthly 6 --prune
```

For RWGCMD01's repository, run the same command with `/srv/backup/rwgcmd01`, `--tag workstation` and that repository's own password. For CA01's, use `/srv/backup/ca01` and `--tag ca`.

Running it as `rest-server` keeps the repository files owned by the service account.

## Restore

On DC01, or on a rebuilt DC01, in PowerShell as Administrator, with the same environment variables the backup script sets:

```powershell
C:\Tools\restic\restic.exe snapshots --tag systemstate
C:\Tools\restic\restic.exe restore latest --target E:\restore
```

restic keeps the drive letter as a folder, so this lands in `E:\restore\E\WindowsImageBackup`. Move that `WindowsImageBackup` folder to the root of a spare volume (wbadmin only looks there), then run `wbadmin get versions -backupTarget:E:` and restore the system state in Directory Services Restore Mode. Practise this on an isolated VLAN (Phase 2 restore test). Never restore over a DC while DC02 is replicating.

### Restore the issuing CA (decision 029)

On a rebuilt CA01 (same hostname, joined to the domain, in PowerShell as Administrator), restore the newest `ca` snapshot with restic as above into an empty folder. Then follow Microsoft's CA migration steps:

1. Install the AD CS role with the existing key: import the `.p12` (its password is the restic repository password).
2. Restore the database with `Restore-CARoleService`.
3. Compare `certsvc-configuration.reg` with the new server before importing it, then restart `certsvc`.
4. Copy `PKI` back to `C:\PKI`, publish the templates listed in `published-templates.txt`, and publish a new CRL.

Don't run the old and the rebuilt CA01 at the same time.
