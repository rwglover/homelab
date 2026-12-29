#Requires -RunAsAdministrator
<#
.SYNOPSIS  Daily off-site backup of RWGCMD01 and the GitHub repos to gw01, with restic.
.DESCRIPTION
  1. Refreshes a full mirror (all branches and tags) of each repo in repos.txt,
     using a read-only GitHub token.
  2. restic encrypts the folders in paths.txt, plus the mirrors, and sends them
     to the append-only rest-server on gw01 (172.20.98.2:8000) through the
     WireGuard tunnel. A volume shadow copy is used, so open files are included.
  3. On -CheckDay, restic also verifies 5% of the stored data.

  Runs as SYSTEM from the "RWG Workstation Backup" scheduled task that
  Install-WorkstationBackup.ps1 registers. Each run writes a log to
  <ToolsDir>\logs and an Application event, source RWG-Backup:
  1000 = success, 1001 = finished with warnings, 1002 = failed.
  The same number goes to mon01 as one syslog line, which Zabbix alerts on.

  If GitHub can't be reached, the last good mirror is still backed up and the
  run ends with a warning.
.EXAMPLE   .\Backup-WorkstationOffsite.ps1
#>

param(
    [string]$ToolsDir = 'C:\Tools\restic',
    [string]$RestHost = '172.20.98.2',
    [int]   $RestPort = 8000,
    [string]$RestUser = 'rwgcmd01',
    [string]$CheckDay = 'Sunday',
    [string]$SyslogHost = '172.20.10.31'
)

$ErrorActionPreference = 'Stop'
$EventSource = 'RWG-Backup'
$LogDir = Join-Path $ToolsDir 'logs'
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$log = Join-Path $LogDir "workstation-$(Get-Date -Format yyyyMMdd-HHmm).log"
Start-Transcript -Path $log | Out-Null

$warnings = New-Object System.Collections.Generic.List[string]
$secretVars = 'RESTIC_REST_PASSWORD', 'GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_0', 'GIT_CONFIG_VALUE_0',
              'GIT_CONFIG_KEY_1', 'GIT_CONFIG_VALUE_1'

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
    Send-Status $Id 'workstation'
}

# Reads a list file: one entry per line, blank lines and # comments ignored.
function Get-ListFile([string]$Path) {
    @(Get-Content -Path $Path | ForEach-Object { $_.Trim() } | Where-Object { $_ -and -not $_.StartsWith('#') })
}

$exitCode = 0
try {
    # ------------------------------------------------------------ checks
    $restic    = Join-Path $ToolsDir 'restic.exe'
    $repoPass  = Join-Path $ToolsDir 'repo.pass'
    $restPass  = Join-Path $ToolsDir 'rest.pass'
    $ghToken   = Join-Path $ToolsDir 'github.token'
    $gitPath   = Join-Path $ToolsDir 'git.path'
    $pathsFile = Join-Path $ToolsDir 'paths.txt'
    $reposFile = Join-Path $ToolsDir 'repos.txt'
    $excludes  = Join-Path $ToolsDir 'excludes.txt'
    foreach ($f in $restic, $repoPass, $restPass, $ghToken, $gitPath, $pathsFile, $reposFile, $excludes) {
        if (-not (Test-Path $f)) { throw "$f is missing. Run Install-WorkstationBackup.ps1 -Commit." }
    }

    # ------------------------------------------------------------ 1. GitHub mirrors
    Write-Host '=== GitHub mirrors ==='
    $git     = (Get-Content -Path $gitPath -Raw).Trim()
    $mirrors = Join-Path $ToolsDir 'mirrors'
    New-Item -ItemType Directory -Path $mirrors -Force | Out-Null

    # The token goes through environment variables, so it never shows up in a
    # process command line, a remote URL or the mirror's config file.
    $token = (Get-Content -Path $ghToken -Raw).Trim()
    $basic = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("x-access-token:$token"))
    $env:GIT_TERMINAL_PROMPT = '0'
    $env:GIT_CONFIG_COUNT    = '2'
    $env:GIT_CONFIG_KEY_0    = 'http.https://github.com/.extraHeader'
    $env:GIT_CONFIG_VALUE_0  = "Authorization: Basic $basic"
    $env:GIT_CONFIG_KEY_1    = 'http.followRedirects'
    $env:GIT_CONFIG_VALUE_1  = 'initial'
    Remove-Variable token, basic

    foreach ($repo in Get-ListFile $reposFile) {
        $target = Join-Path $mirrors ($repo.Replace('/', '_') + '.git')
        if (Test-Path (Join-Path $target 'HEAD')) {
            & $git -C $target remote update --prune | Out-Host
        } else {
            & $git clone --quiet --mirror "https://github.com/$repo.git" $target | Out-Host
        }
        if ($LASTEXITCODE -ne 0) {
            $warnings.Add("GitHub mirror of $repo failed (git exit $LASTEXITCODE). Has the token expired?")
        } else { Write-Host "$repo mirrored" }
    }
    foreach ($v in $secretVars) { Remove-Item "Env:\$v" -ErrorAction SilentlyContinue }

    # ------------------------------------------------------------ 2. off-site copy
    $sources = @()
    foreach ($p in Get-ListFile $pathsFile) {
        if (Test-Path -LiteralPath $p) { $sources += $p } else { $warnings.Add("$p not found, so it was not backed up.") }
    }
    if ($sources.Count -eq 0) { throw 'None of the folders in paths.txt exist. Nothing was backed up.' }
    $sources += $mirrors

    Write-Host "=== Checking gw01 at ${RestHost}:$RestPort ==="
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $wait = $tcp.BeginConnect($RestHost, $RestPort, $null, $null)
        if (-not $wait.AsyncWaitHandle.WaitOne(10000) -or -not $tcp.Connected) {
            throw "Cannot reach ${RestHost}:$RestPort. Is this PC on the lab network and the WireGuard tunnel up?"
        }
    } finally { $tcp.Close() }

    $env:RESTIC_REPOSITORY    = "rest:http://${RestHost}:$RestPort/$RestUser/"
    $env:RESTIC_PASSWORD_FILE = $repoPass
    $env:RESTIC_REST_USERNAME = $RestUser
    $env:RESTIC_REST_PASSWORD = (Get-Content -Path $restPass -Raw).Trim()
    $env:RESTIC_CACHE_DIR     = Join-Path $ToolsDir 'cache'

    Write-Host '=== restic backup ==='
    & $restic backup @sources --use-fs-snapshot --iexclude-file $excludes --exclude-larger-than 500M --tag workstation --host $env:COMPUTERNAME | Out-Host
    switch ($LASTEXITCODE) {
        0       { }
        3       { $warnings.Add('restic could not read some files (exit 3). The snapshot was still saved.') }
        10      { throw 'restic: repository does not exist (exit 10). Run Install-WorkstationBackup.ps1 -Commit.' }
        12      { throw 'restic: wrong repository password (exit 12).' }
        default { throw "restic backup exited with $LASTEXITCODE." }
    }

    # ------------------------------------------------------------ 3. weekly check
    if ((Get-Date).DayOfWeek.ToString() -eq $CheckDay) {
        Write-Host '=== restic check (5% of data) ==='
        & $restic check --read-data-subset=5% | Out-Host
        if ($LASTEXITCODE -ne 0) { $warnings.Add("restic check exited with $LASTEXITCODE. Look at the log before trusting this repository.") }
    }

    & $restic snapshots --latest 3 --tag workstation | Out-Host

    if ($warnings.Count -gt 0) {
        Write-Result 1001 'Warning' ("Workstation backup finished with warnings: " + ($warnings -join ' ') + " Log: $log")
    } else {
        Write-Result 1000 'Information' "Workstation backup OK: files and GitHub mirrors sent to gw01. Log: $log"
    }
}
catch {
    $exitCode = 1
    Write-Result 1002 'Error' "Workstation backup FAILED: $($_.Exception.Message) Log: $log"
}
finally {
    foreach ($v in $secretVars) { Remove-Item "Env:\$v" -ErrorAction SilentlyContinue }
    # Keep the newest 30 logs.
    Get-ChildItem -Path $LogDir -Filter 'workstation-*.log' | Sort-Object LastWriteTime -Descending |
        Select-Object -Skip 30 | Remove-Item -Force -ErrorAction SilentlyContinue
    Stop-Transcript | Out-Null
}
exit $exitCode
