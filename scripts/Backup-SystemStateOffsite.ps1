#Requires -RunAsAdministrator
<#
.SYNOPSIS  Nightly DC01 system-state backup, copied off-site to gw01 with restic.
.DESCRIPTION
  1. wbadmin writes a system-state backup to the local backup volume (E:).
  2. Local versions beyond -KeepLocalVersions are deleted.
  3. restic encrypts E:\WindowsImageBackup and sends it to the append-only
     rest-server on gw01 (172.20.98.2:8000), through the WireGuard tunnel.
  4. On -CheckDay, restic also verifies 5% of the stored data.

  Runs as SYSTEM from the "RWG Offsite Backup" scheduled task that
  Install-OffsiteBackup.ps1 registers. Each run writes a log to
  <ToolsDir>\logs and an Application event, source RWG-Backup:
  1000 = success, 1001 = finished with warnings, 1002 = failed.
  The same number goes to mon01 as one syslog line, which Zabbix alerts on.

  The rest-server is append-only, so this script can add snapshots but can
  never delete or change them. Pruning happens on gw01 (cloud/gw01/README.md).
.EXAMPLE   .\Backup-SystemStateOffsite.ps1
#>

param(
    [string]$BackupVolume      = 'E:',
    [int]   $KeepLocalVersions = 7,
    [string]$ToolsDir          = 'C:\Tools\restic',
    [string]$RestHost          = '172.20.98.2',
    [int]   $RestPort          = 8000,
    [string]$RestUser          = 'dc01',
    [string]$CheckDay          = 'Sunday',
    [string]$SyslogHost        = '172.20.10.31'
)

$ErrorActionPreference = 'Stop'
$EventSource = 'RWG-Backup'
$LogDir = Join-Path $ToolsDir 'logs'
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$log = Join-Path $LogDir "backup-$(Get-Date -Format yyyyMMdd-HHmm).log"
Start-Transcript -Path $log | Out-Null

$warnings = New-Object System.Collections.Generic.List[string]

# Sends one status line to rsyslog on mon01, where Zabbix alerts on it (decision
# 030). A mon01 outage must never fail a backup, so errors are only logged.
function Send-Status([int]$Id, [string]$Job) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $wait = $client.BeginConnect($SyslogHost, 514, $null, $null)
        if (-not $wait.AsyncWaitHandle.WaitOne(5000) -or -not $client.Connected) { throw 'no connection' }
        $sev  = switch ($Id) { 1000 { 6 } 1001 { 4 } default { 3 } }
        $line = "<$(16 * 8 + $sev)>1 $([DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')) $env:COMPUTERNAME RWG-Backup - - - id=$Id job=$Job"
        $data = [Text.Encoding]::ASCII.GetBytes("$($line.Length) $line")
        $client.GetStream().Write($data, 0, $data.Length)
    } catch { Write-Host "Status not sent to mon01 (${SyslogHost}:514): $($_.Exception.Message)" }
    finally { $client.Close() }
}

function Write-Result([int]$Id, [string]$Type, [string]$Msg) {
    Write-Host "[$Type] $Msg"
    if ([System.Diagnostics.EventLog]::SourceExists($EventSource)) {
        Write-EventLog -LogName Application -Source $EventSource -EventId $Id -EntryType $Type -Message $Msg
    }
    Send-Status $Id 'systemstate'
}

function Stop-Backup([string]$Msg) {
    Write-Result 1002 'Error' "Off-site backup FAILED: $Msg Log: $log"
    Stop-Transcript | Out-Null
    exit 1
}

try {
    # ------------------------------------------------------------ checks
    $restic   = Join-Path $ToolsDir 'restic.exe'
    $repoPass = Join-Path $ToolsDir 'repo.pass'
    $restPass = Join-Path $ToolsDir 'rest.pass'
    foreach ($f in $restic, $repoPass, $restPass) {
        if (-not (Test-Path $f)) { Stop-Backup "$f is missing. Run Install-OffsiteBackup.ps1 -Commit." }
    }
    if (-not (Test-Path "$BackupVolume\")) { Stop-Backup "Backup volume $BackupVolume not found." }

    # ------------------------------------------------------------ 1. system state
    Write-Host "=== wbadmin system-state backup to $BackupVolume ==="
    & wbadmin.exe start systemstatebackup "-backupTarget:$BackupVolume" -quiet
    if ($LASTEXITCODE -ne 0) { Stop-Backup "wbadmin exited with $LASTEXITCODE." }

    # ------------------------------------------------------------ 2. local retention
    Write-Host "=== Keeping the newest $KeepLocalVersions local versions ==="
    # wbadmin delete fails when there is nothing to delete, so only call it once
    # there are more versions than we keep (otherwise every early night warns).
    $versions = @(& wbadmin.exe get versions "-backupTarget:$BackupVolume" | Select-String -Pattern '^Version identifier').Count
    if ($versions -gt $KeepLocalVersions) {
        & wbadmin.exe delete systemstatebackup "-keepVersions:$KeepLocalVersions" "-backupTarget:$BackupVolume" -quiet
        if ($LASTEXITCODE -ne 0) { $warnings.Add("wbadmin delete exited with $LASTEXITCODE (old local versions kept).") }
    } else {
        Write-Host "$versions local version(s), nothing to delete yet."
    }

    # ------------------------------------------------------------ 3. off-site copy
    Write-Host "=== Checking gw01 at ${RestHost}:$RestPort ==="
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $wait = $tcp.BeginConnect($RestHost, $RestPort, $null, $null)
        if (-not $wait.AsyncWaitHandle.WaitOne(10000) -or -not $tcp.Connected) {
            Stop-Backup "Cannot reach ${RestHost}:$RestPort. Is the WireGuard tunnel up? The local backup on $BackupVolume is fine."
        }
    } finally { $tcp.Close() }

    $env:RESTIC_REPOSITORY    = "rest:http://${RestHost}:$RestPort/$RestUser/"
    $env:RESTIC_PASSWORD_FILE = $repoPass
    $env:RESTIC_REST_USERNAME = $RestUser
    $env:RESTIC_REST_PASSWORD = (Get-Content -Path $restPass -Raw).Trim()
    $env:RESTIC_CACHE_DIR     = Join-Path $ToolsDir 'cache'

    Write-Host '=== restic backup ==='
    & $restic backup "$BackupVolume\WindowsImageBackup" --tag systemstate --host $env:COMPUTERNAME
    switch ($LASTEXITCODE) {
        0       { }
        3       { $warnings.Add('restic could not read some files (exit 3). The snapshot was still saved.') }
        12      { Stop-Backup 'restic: wrong repository password (exit 12).' }
        10      { Stop-Backup 'restic: repository does not exist (exit 10). Run Install-OffsiteBackup.ps1 -Commit.' }
        default { Stop-Backup "restic backup exited with $LASTEXITCODE." }
    }

    # ------------------------------------------------------------ 4. weekly check
    if ((Get-Date).DayOfWeek.ToString() -eq $CheckDay) {
        Write-Host '=== restic check (5% of data) ==='
        & $restic check --read-data-subset=5%
        if ($LASTEXITCODE -ne 0) { $warnings.Add("restic check exited with $LASTEXITCODE. Look at the log before trusting this repository.") }
    }

    & $restic snapshots --latest 3 --tag systemstate

    if ($warnings.Count -gt 0) {
        Write-Result 1001 'Warning' ("Off-site backup finished with warnings: " + ($warnings -join ' ') + " Log: $log")
    } else {
        Write-Result 1000 'Information' "Off-site backup OK: system state saved to $BackupVolume and sent to gw01. Log: $log"
    }
}
catch {
    Stop-Backup "$($_.Exception.Message)"
}
finally {
    Remove-Item Env:\RESTIC_REST_PASSWORD -ErrorAction SilentlyContinue
    # Keep the newest 30 logs.
    Get-ChildItem -Path $LogDir -Filter 'backup-*.log' | Sort-Object LastWriteTime -Descending |
        Select-Object -Skip 30 | Remove-Item -Force -ErrorAction SilentlyContinue
}

Stop-Transcript | Out-Null
exit 0
