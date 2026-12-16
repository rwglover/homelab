#Requires -RunAsAdministrator
<#
.SYNOPSIS  Sets up DC01's nightly off-site system-state backup to gw01.
.DESCRIPTION
  Dry run by default: checks only, changes nothing. With -Commit it:
    1. installs Windows Server Backup if missing
    2. creates C:\Tools\restic, readable by SYSTEM and Administrators only
    3. downloads restic (pinned version, SHA-256 checked)
    4. stores the rest-server password you set on gw01, and generates the
       restic repository password (shown once: save it in your password manager)
    5. creates the RWG-Backup event source
    6. initialises the repository on gw01 if it doesn't exist yet
    7. copies Backup-SystemStateOffsite.ps1 into C:\Tools\restic and registers
       the "RWG Offsite Backup" scheduled task (daily, as SYSTEM)
  Safe to re-run: each step skips what is already done.

  Before you run it: gw01 is set up (cloud/gw01/README.md), the WireGuard
  tunnel is up, fw01 allows DC01 -> 172.20.98.2 TCP 8000, and DC01 has a
  second disk mounted as E:.
.EXAMPLE   .\Install-OffsiteBackup.ps1            # dry run: checks only
.EXAMPLE   .\Install-OffsiteBackup.ps1 -Commit    # sets everything up
#>

param(
    [string]$BackupVolume = 'E:',
    [string]$ToolsDir     = 'C:\Tools\restic',
    [string]$RestHost     = '172.20.98.2',
    [int]   $RestPort     = 8000,
    [string]$RestUser     = 'dc01',
    [string]$RunAt        = '03:30',
    [switch]$Commit
)

$ErrorActionPreference = 'Stop'
$TaskName      = 'RWG Offsite Backup'
$EventSource   = 'RWG-Backup'
$ResticVersion = '0.20.0'
$ResticSha256  = 'bba9061c3dce081701ab353ec8cb73a78be73b71a538aad560f2d1067602b7fe'
$ResticUrl     = "https://github.com/restic/restic/releases/download/v$ResticVersion/restic_${ResticVersion}_windows_amd64.zip"

$restic   = Join-Path $ToolsDir 'restic.exe'
$repoPass = Join-Path $ToolsDir 'repo.pass'
$restPass = Join-Path $ToolsDir 'rest.pass'
$fail = 0

function Write-Step($Msg, $Status) {
    $color = @{ OK='Green'; WARN='Yellow'; FAIL='Red'; INFO='Cyan'; TODO='Magenta' }[$Status]
    Write-Host "[$Status] $Msg" -ForegroundColor $color
}

function New-RandomSecret([int]$Bytes = 32) {
    $buf = New-Object byte[] $Bytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($buf); $rng.Dispose()
    # URL-safe base64 without padding: no characters that need quoting anywhere.
    [Convert]::ToBase64String($buf).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function ConvertFrom-Secure([securestring]$s) {
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}

if (-not $Commit) { Write-Step 'Dry run: nothing will change. Add -Commit to set things up.' INFO }

# ---------------------------------------------------------------- checks
if (-not (Test-Path "$BackupVolume\")) {
    Write-Step "Backup volume $BackupVolume not found. Add a second disk to DC01 in Proxmox and format it as $BackupVolume first." FAIL
    $fail++
} else {
    $vol = Get-Volume -DriveLetter $BackupVolume.TrimEnd(':')
    Write-Step ("Backup volume {0} ({1:N0} GB free)" -f $BackupVolume, ($vol.SizeRemaining / 1GB)) OK
}

$tcp = New-Object System.Net.Sockets.TcpClient
try {
    $wait = $tcp.BeginConnect($RestHost, $RestPort, $null, $null)
    $reachable = $wait.AsyncWaitHandle.WaitOne(5000) -and $tcp.Connected
} catch { $reachable = $false } finally { $tcp.Close() }
if ($reachable) { Write-Step "gw01 rest-server answers on ${RestHost}:$RestPort" OK }
else { Write-Step "Cannot reach ${RestHost}:$RestPort (tunnel down, fw01 rule missing, or rest-server not running). Repository init will be skipped." WARN }

$backupScript = Join-Path $PSScriptRoot 'Backup-SystemStateOffsite.ps1'
if (-not (Test-Path $backupScript)) { Write-Step "Backup-SystemStateOffsite.ps1 must sit next to this script" FAIL; $fail++ }

if ($fail -gt 0) { Write-Step "$fail check(s) failed. Fix them and run again." FAIL; exit 1 }

# ---------------------------------------------------------------- 1. Windows Server Backup
$wsb = Get-WindowsFeature -Name Windows-Server-Backup
if ($wsb.Installed) { Write-Step 'Windows Server Backup is installed' OK }
elseif ($Commit) { Install-WindowsFeature -Name Windows-Server-Backup | Out-Null; Write-Step 'Installed Windows Server Backup' OK }
else { Write-Step 'Would install Windows Server Backup' TODO }

# ---------------------------------------------------------------- 2. tools folder
if ($Commit) {
    foreach ($d in $ToolsDir, (Join-Path $ToolsDir 'logs'), (Join-Path $ToolsDir 'cache')) {
        New-Item -ItemType Directory -Path $d -Force | Out-Null
    }
    # SYSTEM (S-1-5-18) and Administrators (S-1-5-32-544) only; SIDs avoid language issues.
    & icacls.exe $ToolsDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Step "icacls on $ToolsDir failed" FAIL; exit 1 }
    Write-Step "$ToolsDir is locked to SYSTEM and Administrators" OK
} else { Write-Step "Would create $ToolsDir (SYSTEM and Administrators only)" TODO }

# ---------------------------------------------------------------- 3. restic
if (Test-Path $restic) {
    Write-Step "restic present: $((& $restic version) -join ' ')" OK
} elseif ($Commit) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $zip = Join-Path $env:TEMP "restic_$ResticVersion.zip"
    Invoke-WebRequest -Uri $ResticUrl -OutFile $zip -UseBasicParsing
    $hash = (Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $ResticSha256) { Remove-Item $zip -Force; Write-Step "restic download hash mismatch ($hash). Not installed." FAIL; exit 1 }
    $tmp = Join-Path $env:TEMP "restic_$ResticVersion"
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    Move-Item -Path (Join-Path $tmp "restic_${ResticVersion}_windows_amd64.exe") -Destination $restic -Force
    Remove-Item $zip, $tmp -Recurse -Force
    Write-Step "Installed restic $ResticVersion (SHA-256 verified)" OK
} else { Write-Step "Would download restic $ResticVersion and check its SHA-256" TODO }

# ---------------------------------------------------------------- 4. secrets
if (Test-Path $restPass) { Write-Step 'rest-server password already stored' OK }
elseif ($Commit) {
    $a = ConvertFrom-Secure (Read-Host -AsSecureString "Password you set for user '$RestUser' on gw01 (htpasswd)")
    $b = ConvertFrom-Secure (Read-Host -AsSecureString 'Same password again')
    if (-not $a -or $a -ne $b) { Write-Step 'Passwords empty or different. Nothing stored.' FAIL; exit 1 }
    Set-Content -Path $restPass -Value $a -NoNewline -Encoding ASCII
    Remove-Variable a, b
    Write-Step "Stored rest-server password in $restPass" OK
} else { Write-Step 'Would ask for the gw01 rest-server password' TODO }

if (Test-Path $repoPass) { Write-Step 'restic repository password already stored' OK }
elseif ($Commit) {
    $secret = New-RandomSecret
    Set-Content -Path $repoPass -Value $secret -NoNewline -Encoding ASCII
    Write-Host ''
    Write-Host '  restic repository password (shown once):' -ForegroundColor Yellow
    Write-Host "  $secret" -ForegroundColor Yellow
    Write-Host '  Save it in your password manager now. Without it the off-site backups cannot be opened.' -ForegroundColor Yellow
    Remove-Variable secret
    do { $ok = Read-Host "Type SAVED once it's in your password manager" } until ($ok -ceq 'SAVED')
    Clear-Host
    Write-Step "Stored repository password in $repoPass" OK
} else { Write-Step 'Would generate the restic repository password and show it once' TODO }

# ---------------------------------------------------------------- 5. event source
if ([System.Diagnostics.EventLog]::SourceExists($EventSource)) { Write-Step "Event source $EventSource exists" OK }
elseif ($Commit) { New-EventLog -LogName Application -Source $EventSource; Write-Step "Created event source $EventSource" OK }
else { Write-Step "Would create Application event source $EventSource" TODO }

# ---------------------------------------------------------------- 6. repository
if ($Commit -and $reachable -and (Test-Path $restic)) {
    $env:RESTIC_REPOSITORY    = "rest:http://${RestHost}:$RestPort/$RestUser/"
    $env:RESTIC_PASSWORD_FILE = $repoPass
    $env:RESTIC_REST_USERNAME = $RestUser
    $env:RESTIC_REST_PASSWORD = (Get-Content -Path $restPass -Raw).Trim()
    $env:RESTIC_CACHE_DIR     = Join-Path $ToolsDir 'cache'
    try {
        # Windows PowerShell turns redirected stderr into errors, so relax Stop for this one call.
        $ErrorActionPreference = 'Continue'
        & $restic cat config *> $null
        $code = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        switch ($code) {
            0  { Write-Step 'Repository on gw01 already exists and the password works' OK }
            10 {
                & $restic init
                if ($LASTEXITCODE -eq 0) { Write-Step 'Initialised the repository on gw01' OK }
                else { Write-Step "restic init exited with $LASTEXITCODE" FAIL; exit 1 }
            }
            12 { Write-Step 'Repository exists but repo.pass is wrong. Restore the right password from your password manager into repo.pass.' FAIL; exit 1 }
            default { Write-Step "restic could not open the repository (exit $LASTEXITCODE). Check the rest-server password and htpasswd user '$RestUser'." FAIL; exit 1 }
        }
    } finally { Remove-Item Env:\RESTIC_REST_PASSWORD -ErrorAction SilentlyContinue }
} elseif ($Commit) { Write-Step 'Skipped repository init: gw01 unreachable or restic missing. Run again once it answers.' WARN }
else { Write-Step "Would initialise rest:http://${RestHost}:$RestPort/$RestUser/ if it doesn't exist" TODO }

# ---------------------------------------------------------------- 7. scheduled task
if ($Commit) {
    $target = Join-Path $ToolsDir 'Backup-SystemStateOffsite.ps1'
    Copy-Item -Path $backupScript -Destination $target -Force
    $arg = "-NoProfile -ExecutionPolicy Bypass -File `"$target`" -BackupVolume $BackupVolume -ToolsDir `"$ToolsDir`" -RestHost $RestHost -RestPort $RestPort -RestUser $RestUser"
    $action    = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg
    $trigger   = New-ScheduledTaskTrigger -Daily -At $RunAt
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings  = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-Step "Scheduled task '$TaskName' runs daily at $RunAt as SYSTEM" OK
    Write-Host ''
    Write-Step "First run now:  Start-ScheduledTask -TaskName '$TaskName'" INFO
    Write-Step "Then check:     Get-ChildItem $ToolsDir\logs | Sort-Object LastWriteTime | Select-Object -Last 1 | Get-Content -Tail 20" INFO
} else { Write-Step "Would register scheduled task '$TaskName' (daily $RunAt, SYSTEM)" TODO }
