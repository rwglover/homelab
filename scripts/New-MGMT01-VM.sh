#!/usr/bin/env bash
# Creates MGMT01, the Tier 0 management VM, on pve01.
# Same layout as DC01 (VM 101): q35, OVMF + EFI disk, TPM 2.0, VirtIO SCSI, VirtIO net on VLAN 20.
#
#   ./New-MGMT01-VM.sh            # dry run: checks, then prints the commands
#   ./New-MGMT01-VM.sh --commit   # checks, then creates the VM (left powered off)
set -euo pipefail

VMID=104
NAME=MGMT01
STORAGE=local-lvm
ISO_STORE=local
OS_ISO=SERVER25_EVAL_x64FRE_en-us.iso
DRIVER_ISO=virtio-win.iso
REFERENCE_VMID=101   # DC01: CPU type is copied from it

COMMIT=0
[[ "${1:-}" == "--commit" ]] && COMMIT=1
[[ $# -gt 1 || ( $# -eq 1 && $COMMIT -eq 0 ) ]] && { echo "Usage: $0 [--commit]" >&2; exit 2; }

ok()   { echo "[OK]   $*"; }
fail() { echo "[FAIL] $*" >&2; exit 1; }

# ---- Pre-change checks
command -v qm >/dev/null || fail "qm not found: run this on the Proxmox host"
qm status "$VMID" >/dev/null 2>&1 && fail "VMID $VMID already exists"
ok "VMID $VMID is free"
qm list | awk 'NR>1 {print $2}' | grep -qx "$NAME" && fail "A VM named $NAME already exists"
ok "No VM named $NAME"
for iso in "$OS_ISO" "$DRIVER_ISO"; do
    path=$(pvesm path "$ISO_STORE:iso/$iso" 2>/dev/null) || fail "Can't resolve $ISO_STORE:iso/$iso"
    [[ -f "$path" ]] || fail "ISO missing: $path"
    ok "ISO present: $iso"
done
pvesm status --storage "$STORAGE" >/dev/null 2>&1 || fail "Storage $STORAGE not available"
ok "Storage $STORAGE available"

CPU=$(qm config "$REFERENCE_VMID" 2>/dev/null | sed -n 's/^cpu: //p')
CPU=${CPU:-x86-64-v2-AES}   # Proxmox's default for new VMs; Server 2025 needs x86-64-v2
ok "CPU type: $CPU"

# ---- Change
CMD=(qm create "$VMID"
    --name "$NAME"
    --ostype win11
    --machine q35
    --bios ovmf
    --efidisk0 "$STORAGE:1,efitype=4m,pre-enrolled-keys=1"
    --tpmstate0 "$STORAGE:1,version=v2.0"
    --cpu "$CPU"
    --sockets 1 --cores 2
    --memory 4096
    --scsihw virtio-scsi-single
    --scsi0 "$STORAGE:64,discard=on,iothread=1"
    --net0 "virtio,bridge=vmbr0,firewall=1,tag=20"
    --ide2 "$ISO_STORE:iso/$OS_ISO,media=cdrom"
    --ide0 "$ISO_STORE:iso/$DRIVER_ISO,media=cdrom"
    --boot "order=scsi0;ide2"
    --agent enabled=1)

if [[ $COMMIT -eq 0 ]]; then
    echo; echo "Dry run. Would run:"; printf ' %q' "${CMD[@]}"; echo
    echo; echo "Rerun with --commit to create the VM."
    exit 0
fi

"${CMD[@]}"
ok "Created VM $VMID ($NAME), powered off"
echo; qm config "$VMID"
echo; echo "Next: start it with 'qm start $VMID' and open its console in the Proxmox web interface."
