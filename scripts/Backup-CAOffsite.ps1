#Requires -RunAsAdministrator
<#
.SYNOPSIS  Nightly off-site backup of the issuing CA (CA01) to gw01, with restic.
.DESCRIPTION
  1. Exports everything needed to rebuild the CA into a locked staging folder:
     the CA database, the CA certificate and private key (a password-protected
     .p12), the CertSvc registry configuration, the list of published
     templates, CAPolicy.inf and the CRL/AIA web folder (C:\PKI).
  2. restic encrypts that folder and sends it to the append-only rest-server on
     gw01 (172.20.98.2:8000) through the WireGuard tunnel.
  3. The staging folder is deleted, so no copy of the key stays on disk.
  4. On -CheckDay, restic also verifies 5% of the stored data.

  The .p12 password is the restic repository password (repo.pass), so there is
  one secret to keep. Runs as SYSTEM from the "RWG CA Backup" scheduled task
  that Install-CABackup.ps1 registers. Each run writes a log to <ToolsDir>\logs
  and an Application event, source RWG-Backup: 1000 = success, 1001 = finished
  with warnings, 1002 = failed.
  The same number goes to mon01 as one syslog line, which Zabbix alerts on.

  certsvc keeps running. A full database backup truncates the CA's transaction
  logs, which is normal.
.EXAMPLE   .\Backup-CAOffsite.ps1
#>

param(
    [string]$ToolsDir = 'C:\Tools\restic',
    [string]$PkiDir   = 'C:\PKI',
    [string]$RestHost = '172.20.98.2',
    [int]   $RestPort = 8000,
    [string]$RestUser = 'ca01',
    [string]$CheckDay = 'Sunday',
    [string]$SyslogHost = '172.20.10.31'
)

$ErrorActionPreference = 'Stop'
$EventSource = 'RWG-Backup'
$LogDir = Join-Path $ToolsDir 'logs'
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$log = Join-Path $LogDir "ca-$(Get-Date -Format yyyyMMdd-HHmm).log"
Start-Transcript -Path $log | Out-Null

$warnings = New-Object System.Collections.Generic.List[string]
$staging  = Join-Path $ToolsDir 'staging'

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
    Send-Status $Id 'ca'
}

$exitCode = 0
try {
    # ------------------------------------------------------------ checks
    $restic   = Join-Path $ToolsDir 'restic.exe'
    $repoPass = Join-Path $ToolsDir 'repo.pass'
    $restPass = Join-Path $ToolsDir 'rest.pass'
    foreach ($f in $restic, $repoPass, $restPass) {
        if (-not (Test-Path $f)) { throw "$f is missing. Run Install-CABackup.ps1 -Commit." }
    }

    # ------------------------------------------------------------ 1. export the CA
    Write-Host '=== Exporting the CA ==='
    if (Test-Path $staging) { Remove-Item -Path $staging -Recurse -Force }
    New-Item -ItemType Directory -Path $staging | Out-Null

    $p12Pass = ConvertTo-SecureString -String (Get-Content -Path $repoPass -Raw).Trim() -AsPlainText -Force
    Backup-CARoleService -Path (Join-Path $staging 'ca') -Password $p12Pass
    if (-not (Get-ChildItem -Path (Join-Path $staging 'ca') -Filter '*.p12')) { throw 'The CA key (.p12) was not exported.' }
    if (-not (Get-ChildItem -Path (Join-Path $staging 'ca') -Filter '*.edb' -Recurse)) { throw 'The CA database (.edb) was not exported.' }

    & reg.exe export 'HKLM\SYSTEM\CurrentControlSet\Services\CertSvc\Configuration' (Join-Path $staging 'certsvc-configuration.reg') /y | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "reg export exited with $LASTEXITCODE." }
    & certutil.exe -catemplates | Set-Content -Path (Join-Path $staging 'published-templates.txt')
    if ($LASTEXITCODE -ne 0) { $warnings.Add("certutil -catemplates exited with $LASTEXITCODE (template list not saved).") }

    $policy = Join-Path $env:SystemRoot 'CAPolicy.inf'
    if (Test-Path $policy) { Copy-Item -Path $policy -Destination $staging } else { Write-Host 'No CAPolicy.inf on this CA.' }
    if (Test-Path $PkiDir) { Copy-Item -Path $PkiDir -Destination (Join-Path $staging 'PKI') -Recurse }
    else { $warnings.Add("$PkiDir not found, so the CRL web folder was not backed up.") }

    # ------------------------------------------------------------ 2. off-site copy
    Write-Host "=== Checking gw01 at ${RestHost}:$RestPort ==="
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $wait = $tcp.BeginConnect($RestHost, $RestPort, $null, $null)
        if (-not $wait.AsyncWaitHandle.WaitOne(10000) -or -not $tcp.Connected) {
            throw "Cannot reach ${RestHost}:$RestPort. Is the WireGuard tunnel up?"
        }
    } finally { $tcp.Close() }

    $env:RESTIC_REPOSITORY    = "rest:http://${RestHost}:$RestPort/$RestUser/"
    $env:RESTIC_PASSWORD_FILE = $repoPass
    $env:RESTIC_REST_USERNAME = $RestUser
    $env:RESTIC_REST_PASSWORD = (Get-Content -Path $restPass -Raw).Trim()
    $env:RESTIC_CACHE_DIR     = Join-Path $ToolsDir 'cache'

    Write-Host '=== restic backup ==='
    & $restic backup $staging --tag ca --host $env:COMPUTERNAME | Out-Host
    switch ($LASTEXITCODE) {
        0       { }
        10      { throw 'restic: repository does not exist (exit 10). Run Install-CABackup.ps1 -Commit.' }
        12      { throw 'restic: wrong repository password (exit 12).' }
        # Exit 3 (some files unreadable) counts as a failure here: half a CA can't be restored.
        default { throw "restic backup exited with $LASTEXITCODE." }
    }

    # ------------------------------------------------------------ 3. weekly check
    if ((Get-Date).DayOfWeek.ToString() -eq $CheckDay) {
        Write-Host '=== restic check (5% of data) ==='
        & $restic check --read-data-subset=5% | Out-Host
        if ($LASTEXITCODE -ne 0) { $warnings.Add("restic check exited with $LASTEXITCODE. Look at the log before trusting this repository.") }
    }

    & $restic snapshots --latest 3 --tag ca | Out-Host
}
catch {
    $exitCode = 1
    $failure = $_.Exception.Message
}
finally {
    Remove-Item Env:\RESTIC_REST_PASSWORD -ErrorAction SilentlyContinue
    if (Test-Path $staging) { Remove-Item -Path $staging -Recurse -Force -ErrorAction SilentlyContinue }
    if (Test-Path $staging) { $warnings.Add("Could not delete $staging. It holds the CA key: delete it by hand.") }
    # Keep the newest 30 logs.
    Get-ChildItem -Path $LogDir -Filter 'ca-*.log' | Sort-Object LastWriteTime -Descending |
        Select-Object -Skip 30 | Remove-Item -Force -ErrorAction SilentlyContinue
}

if ($exitCode -ne 0) {
    Write-Result 1002 'Error' "CA backup FAILED: $failure $($warnings -join ' ') Log: $log"
} elseif ($warnings.Count -gt 0) {
    Write-Result 1001 'Warning' "CA backup finished with warnings: $($warnings -join ' ') Log: $log"
} else {
    Write-Result 1000 'Information' "CA backup OK: database, key and configuration sent to gw01. Log: $log"
}
Stop-Transcript | Out-Null
exit $exitCode
