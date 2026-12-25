#Requires -RunAsAdministrator
<#
.SYNOPSIS  Installs Fluent Bit on DC01 or DC02 to send event logs to mon01 (decision 027).
.DESCRIPTION
  Dry run by default: checks only, changes nothing. With -Commit it:
    1. checks the SHA-256 of the Fluent Bit zip kept next to this script
    2. unpacks it to a staging folder and checks fluent-bit.yaml and
       shape.lua with fluent-bit --dry-run, before touching the service
    3. stops the service if it runs, replaces C:\Program Files\fluent-bit\bin
       and conf with the staged files
    4. creates C:\ProgramData\fluent-bit (bookmarks and buffer), readable by
       SYSTEM and Administrators only
    5. creates the "fluent-bit" service if missing (LocalSystem, automatic),
       sets restart-on-failure, and starts it
  Safe to re-run: a configuration that fails the dry run never replaces a
  working one.

  The DC downloads nothing. Download the zip on RWGCMD01 from the official
  Fluent Bit Windows download page and copy it next to this script.

  Before you run it: mon01 listens on TCP 514, and fw01 allows this DC to
  mon01 on TCP 514 (plans/central-syslog.md). Copy this script,
  monitoring\syslog\windows\fluent-bit.yaml, shape.lua and the zip into one
  folder on the DC, C:\Tools\syslog, writable by Administrators only.

  The version and SHA-256 are pinned below. The script refuses a zip whose
  hash doesn't match: never "fix" a mismatch by pasting in the hash it got.
  To move to a newer release, pass -Version and -Sha256 from the official
  download page.
.EXAMPLE   .\Install-SyslogForwarder.ps1            # dry run: checks only
.EXAMPLE   .\Install-SyslogForwarder.ps1 -Commit    # install
#>

param(
    # Pinned release. Hash read from the official Fluent Bit Windows download
    # page (docs.fluentbit.io, installation > downloads > windows) on
    # 2026-12-21. Compare it with that page again before the first -Commit.
    [string]$Version = '5.2.2',
    [ValidatePattern('^[0-9a-fA-F]{64}$')]
    [string]$Sha256  = 'a6d778eb26205f03df2056101883df6d899859d268a67ce2eb696084d0e95f3a',
    [string]$Collector = '172.20.10.31',
    [int]   $Port      = 514,
    [switch]$Commit
)

$ErrorActionPreference = 'Stop'
$ServiceName = 'fluent-bit'
$InstallDir  = 'C:\Program Files\fluent-bit'
$DataDir     = 'C:\ProgramData\fluent-bit'
$zip         = Join-Path $PSScriptRoot "fluent-bit-$Version-win64.zip"
$exe         = Join-Path $InstallDir 'bin\fluent-bit.exe'
$confFile    = Join-Path $InstallDir 'conf\fluent-bit.yaml'
$fail = 0

function Write-Step($Msg, $Status) {
    $color = @{ OK='Green'; WARN='Yellow'; FAIL='Red'; INFO='Cyan'; TODO='Magenta' }[$Status]
    Write-Host "[$Status] $Msg" -ForegroundColor $color
}

if (-not $Commit) { Write-Step 'Dry run: nothing will change. Add -Commit to install.' INFO }

# ---------------------------------------------------------------- checks
if ($env:COMPUTERNAME -notin @('DC01', 'DC02')) {
    Write-Step "This is $env:COMPUTERNAME. Run this on DC01 or DC02 only." FAIL
    exit 1
}
Write-Step "Host $env:COMPUTERNAME" OK

foreach ($f in 'fluent-bit.yaml', 'shape.lua', "fluent-bit-$Version-win64.zip") {
    if (Test-Path (Join-Path $PSScriptRoot $f)) { Write-Step "$f found next to the script" OK }
    else { Write-Step "$f is missing from $PSScriptRoot." FAIL; $fail++ }
}

$yaml = Join-Path $PSScriptRoot 'fluent-bit.yaml'
if ((Test-Path $yaml) -and -not (Select-String -Path $yaml -SimpleMatch "host: $Collector" -Quiet)) {
    Write-Step "fluent-bit.yaml doesn't send to $Collector. Check the output's host line." FAIL
    $fail++
}

$tcp = New-Object System.Net.Sockets.TcpClient
try {
    $wait = $tcp.BeginConnect($Collector, $Port, $null, $null)
    $reachable = $wait.AsyncWaitHandle.WaitOne(5000) -and $tcp.Connected
} catch { $reachable = $false } finally { $tcp.Close() }
if ($reachable) { Write-Step "mon01 $Collector TCP $Port reachable" OK }
else { Write-Step "Can't reach $Collector TCP $Port. Check rsyslog on mon01 and the fw01 rule for this DC." FAIL; $fail++ }

$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($svc) { Write-Step "Service $ServiceName exists ($($svc.Status)); it will be updated" INFO }
else { Write-Step "Service $ServiceName not installed yet" TODO }

if ($fail) { Write-Step "$fail check(s) failed. Fix them first." FAIL; exit 1 }
if (-not $Commit) { Write-Step 'Checks passed. Run again with -Commit to install.' OK; exit 0 }

# ---------------------------------------------------------------- install
$got = (Get-FileHash -Path $zip -Algorithm SHA256).Hash
if ($got -ne $Sha256) {
    Write-Step "SHA-256 mismatch. Expected $Sha256, got $got. Nothing installed." FAIL
    exit 1
}
Write-Step 'SHA-256 matches' OK

# Stage and check before the running service is touched.
$stage = Join-Path $env:TEMP "fluent-bit-$Version-stage"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
Expand-Archive -Path $zip -DestinationPath $stage
$found = Get-ChildItem -Path $stage -Filter 'fluent-bit.exe' -Recurse | Select-Object -First 1
if (-not $found) { Write-Step 'fluent-bit.exe not found in the zip.' FAIL; exit 1 }
$root = $found.Directory.Parent.FullName          # ...\fluent-bit-<ver>-win64
$stageConf = Join-Path $root 'conf'
Copy-Item -Path (Join-Path $PSScriptRoot 'fluent-bit.yaml') -Destination $stageConf -Force
Copy-Item -Path (Join-Path $PSScriptRoot 'shape.lua') -Destination $stageConf -Force
# The YAML names shape.lua by its installed path, so point the check at the staged copy.
$checkYaml = Join-Path $stageConf 'fluent-bit-check.yaml'
(Get-Content (Join-Path $stageConf 'fluent-bit.yaml') -Raw).Replace(
    'C:\Program Files\fluent-bit\conf\shape.lua', (Join-Path $stageConf 'shape.lua')) |
    Set-Content -Path $checkYaml -Encoding ASCII
& $found.FullName -c $checkYaml --dry-run
if ($LASTEXITCODE) {
    Write-Step 'fluent-bit --dry-run rejected the configuration. Nothing changed.' FAIL
    Remove-Item $stage -Recurse -Force
    exit 1
}
Remove-Item $checkYaml -Force
Write-Step 'Staged configuration valid' OK

if ($svc -and $svc.Status -ne 'Stopped') { Stop-Service -Name $ServiceName; Write-Step 'Service stopped' OK }

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
foreach ($d in 'bin', 'conf') {               # replace, so no old DLLs linger
    $target = Join-Path $InstallDir $d
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
    Copy-Item -Path (Join-Path $root $d) -Destination $target -Recurse
}
Remove-Item $stage -Recurse -Force
Write-Step "Fluent Bit $Version in $InstallDir" OK

New-Item -ItemType Directory -Path (Join-Path $DataDir 'storage') -Force | Out-Null
# SYSTEM and Administrators only, no inheritance.
& icacls.exe $DataDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE) { Write-Step "icacls failed on $DataDir" FAIL; exit 1 }
Write-Step "$DataDir locked to SYSTEM and Administrators" OK

if (-not $svc) {
    New-Service -Name $ServiceName -DisplayName 'Fluent Bit (event logs to mon01)' `
        -BinaryPathName "`"$exe`" -c `"$confFile`"" -StartupType Automatic | Out-Null
    Write-Step 'Service created (LocalSystem, automatic)' OK
}
# Restart after 60 s on the first three failures in a day. Set on every run.
& sc.exe failure $ServiceName reset= 86400 actions= restart/60000/restart/60000/restart/60000 | Out-Null
if ($LASTEXITCODE) { Write-Step 'sc.exe failure could not set restart-on-failure' WARN }

Start-Service -Name $ServiceName
Start-Sleep -Seconds 5
$svc = Get-Service -Name $ServiceName
if ($svc.Status -eq 'Running') { Write-Step 'Service running' OK }
else { Write-Step "Service is $($svc.Status). Check the System log for errors." FAIL; exit 1 }

Write-Step "Done. On mon01: tail -f /var/log/remote/$($env:COMPUTERNAME.ToLower())/`$(date +%F).log" INFO
