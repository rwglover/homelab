#Requires -RunAsAdministrator
<#
.SYNOPSIS  Sets up RWGCMD01, the physical workstation used to manage the lab.
.DESCRIPTION
  Installs the admin toolset, enables Remote Desktop over Tailscale, creates an
  SSH key and host aliases, and makes working folders. Safe to re-run: each
  step skips what is already done. Writes a transcript log next to the script.
  RSAT is NOT installed by default: AD admin with Tier 0 credentials belongs on
  MGMT01, not on a workstation [007]. Use -IncludeRsat only if that changes.
.EXAMPLE   .\Initialize-RWGCMD01.ps1
.EXAMPLE   .\Initialize-RWGCMD01.ps1 -IncludeRsat
#>

param([switch]$IncludeRsat)

$ErrorActionPreference = 'Continue'
$log = Join-Path $PSScriptRoot "Initialize-RWGCMD01-$(Get-Date -Format yyyyMMdd-HHmm).log"
Start-Transcript -Path $log | Out-Null

function Step($msg) { Write-Host "`n=== $msg ===" -ForegroundColor Cyan }

# ---------------------------------------------------------------- 1. Apps
Step "Installing apps with winget"
$apps = @(
    'Microsoft.WindowsTerminal',      # tabbed terminal
    'Microsoft.PowerShell',           # PowerShell 7
    'Git.Git',
    'GitHub.cli',
    'Microsoft.VisualStudioCode',
    'Tailscale.Tailscale',            # remote access from work laptop
    'Anthropic.Claude',               # Claude desktop app
    'Bitwarden.Bitwarden',            # password manager (swap if you use another)
    'WinSCP.WinSCP',                  # file copy to Proxmox / Linux boxes
    'Microsoft.Sysinternals.RDCMan',  # one window for all RDP sessions
    'Microsoft.Sysinternals.Suite',
    'WiresharkFoundation.Wireshark',
    'Insecure.Nmap'
)
$failed = @()
foreach ($id in $apps) {
    $installed = winget list --id $id -e --accept-source-agreements 2>$null | Select-String -SimpleMatch $id
    if ($installed) { Write-Host "  $id already installed"; continue }
    Write-Host "  Installing $id"
    winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { $failed += $id }
}

# ---------------------------------------------------------------- 2. RSAT
if ($IncludeRsat) {
Step "Installing RSAT (AD, DNS, DHCP, Group Policy, Certificates, Server Manager)"
$rsat = @(
    'Rsat.ActiveDirectory.DS-LDS.Tools~~~~0.0.1.0',
    'Rsat.Dns.Tools~~~~0.0.1.0',
    'Rsat.DHCP.Tools~~~~0.0.1.0',
    'Rsat.GroupPolicy.Management.Tools~~~~0.0.1.0',
    'Rsat.CertificateServices.Tools~~~~0.0.1.0',
    'Rsat.ServerManager.Tools~~~~0.0.1.0'
)
foreach ($cap in $rsat) {
    $state = (Get-WindowsCapability -Online -Name $cap).State
    if ($state -eq 'Installed') { Write-Host "  $cap already installed"; continue }
    Write-Host "  Adding $cap (can take a few minutes)"
    Add-WindowsCapability -Online -Name $cap | Out-Null
}
} else { Step "Skipping RSAT (Tier 0 tools stay on MGMT01; use -IncludeRsat to override)" }

# ---------------------------------------------------------------- 3. Remote Desktop in (for Tailscale)
Step "Enabling Remote Desktop with NLA, limited to Tailscale + lab"
Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server' -Name fDenyTSConnections -Value 0
Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp' -Name UserAuthentication -Value 1
Enable-NetFirewallRule -DisplayGroup 'Remote Desktop'
Get-NetFirewallRule -DisplayGroup 'Remote Desktop' |
    Set-NetFirewallRule -RemoteAddress '100.64.0.0/10', '172.20.0.0/16'

# ---------------------------------------------------------------- 4. Power
Step "Never sleep on AC power (so it stays reachable)"
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0

# ---------------------------------------------------------------- 5. SSH key + config
Step "SSH key and config for the lab (current user: $env:USERNAME)"
$sshDir = Join-Path $env:USERPROFILE '.ssh'
New-Item -ItemType Directory -Force -Path $sshDir | Out-Null
$key = Join-Path $sshDir 'id_ed25519'
if (-not (Test-Path $key)) {
    Write-Host "  Creating ed25519 key. Pick a passphrase when asked."
    ssh-keygen -t ed25519 -C "$env:USERNAME@RWGCMD01" -f $key
} else { Write-Host "  Key already exists: $key" }

$cfg = Join-Path $sshDir 'config'
if (-not (Test-Path $cfg) -or -not (Select-String -Path $cfg -Pattern '# homelab-begin' -Quiet)) {
@"

# homelab-begin
Host fw01
    HostName 172.20.10.1
    User admin
Host pve01
    HostName 172.20.10.10
    User root
Host agent01
    HostName 172.20.10.25
Host *
    IdentityFile ~/.ssh/id_ed25519
    ServerAliveInterval 30
# homelab-end
"@ | Add-Content -Path $cfg -Encoding ascii
    Write-Host "  Added lab hosts to $cfg"
} else { Write-Host "  SSH config already has the homelab block" }

# ---------------------------------------------------------------- 6. Folders
Step "Creating C:\repos and C:\Admin"
New-Item -ItemType Directory -Force -Path 'C:\repos', 'C:\Admin' | Out-Null

@"
pfSense (fw01)   https://172.20.10.1
Proxmox (pve)    https://172.20.10.10:8006
Tailscale admin  https://login.tailscale.com/admin/machines
GitHub repo      https://github.com/rwglover/homelab
"@ | Set-Content -Path 'C:\Admin\lab-links.txt'

# ---------------------------------------------------------------- Done
Step "Summary"
if ($failed) {
    Write-Host "These apps did not install. Try 'winget search <name>' and install by hand:" -ForegroundColor Yellow
    $failed | ForEach-Object { Write-Host "  $_" }
} else { Write-Host "All apps installed." -ForegroundColor Green }
Write-Host "Log saved to $log"
Write-Host "Restart the PC once so RSAT and PATH changes take effect."
Stop-Transcript | Out-Null
