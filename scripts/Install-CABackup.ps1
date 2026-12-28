#Requires -RunAsAdministrator
<#
.SYNOPSIS  Sets up CA01's nightly off-site CA backup to gw01.
.DESCRIPTION
  Dry run by default: checks only, changes nothing. With -Commit it:
    1. creates C:\Tools\restic, readable by SYSTEM and Administrators only
    2. installs restic from the restic.exe next to this script (SHA-256 checked;
       CA01 downloads nothing)
    3. stores the rest-server password you set on gw01, and generates the restic
       repository password (shown once: save it in your password manager)
    4. creates the RWG-Backup event source and the repository on gw01
    5. copies Backup-CAOffsite.ps1 into C:\Tools\restic and registers the
       "RWG CA Backup" scheduled task (daily, as SYSTEM)
  Safe to re-run: each step skips what is already done.

  Before you run it: user ca01 exists on gw01 (cloud/gw01/README.md), fw01 allows
  CA01 -> 172.20.98.2 TCP 8000, and restic.exe and Backup-CAOffsite.ps1 sit next
  to this script.
.EXAMPLE   .\Install-CABackup.ps1            # dry run: checks only
.EXAMPLE   .\Install-CABackup.ps1 -Commit    # sets everything up
#>

param(
    [string]$ToolsDir = 'C:\Tools\restic',
    [string]$RestHost = '172.20.98.2',
    [int]   $RestPort = 8000,
    [string]$RestUser = 'ca01',
    [string]$RunAt    = '04:00',
    [switch]$Commit
)

$ErrorActionPreference = 'Stop'
$TaskName     = 'RWG CA Backup'
$EventSource  = 'RWG-Backup'
# restic.exe from restic_0.20.0_windows_amd64.zip
$ResticSha256 = '2683eb2b061f11568b9132ac0242f183ba4b3a0ed7630f1186a57e889c82a0e2'

$restic       = Join-Path $ToolsDir 'restic.exe'
$repoPass     = Join-Path $ToolsDir 'repo.pass'
$restPass     = Join-Path $ToolsDir 'rest.pass'
$resticSource = Join-Path $PSScriptRoot 'restic.exe'
$backupScript = Join-Path $PSScriptRoot 'Backup-CAOffsite.ps1'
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

function Test-ResticHash([string]$Path) {
    (Get-FileHash -Path $Path -Algorithm SHA256).Hash.ToLower() -eq $ResticSha256
}

if (-not $Commit) { Write-Step 'Dry run: nothing will change. Add -Commit to set things up.' INFO }

# ---------------------------------------------------------------- checks
$svc = Get-Service -Name CertSvc -ErrorAction SilentlyContinue
if ($svc -and $svc.Status -eq 'Running') { Write-Step "certsvc is running on $env:COMPUTERNAME" OK }
else { Write-Step "certsvc is not running on $env:COMPUTERNAME. Run this on CA01." FAIL; $fail++ }

if (Get-Command -Name Backup-CARoleService -ErrorAction SilentlyContinue) { Write-Step 'Backup-CARoleService is available' OK }
else { Write-Step 'Backup-CARoleService is missing. Install it: Install-WindowsFeature RSAT-ADCS-Mgmt' FAIL; $fail++ }

$tcp = New-Object System.Net.Sockets.TcpClient
try {
    $wait = $tcp.BeginConnect($RestHost, $RestPort, $null, $null)
    $reachable = $wait.AsyncWaitHandle.WaitOne(5000) -and $tcp.Connected
} catch { $reachable = $false } finally { $tcp.Close() }
if ($reachable) { Write-Step "gw01 rest-server answers on ${RestHost}:$RestPort" OK }
else { Write-Step "Cannot reach ${RestHost}:$RestPort (fw01 rule for CA01 missing, tunnel down, or rest-server not running)" FAIL; $fail++ }

if (-not (Test-Path $restic)) {
    if (-not (Test-Path $resticSource)) { Write-Step 'restic.exe must sit next to this script (copy it from RWGCMD01)' FAIL; $fail++ }
    elseif (-not (Test-ResticHash $resticSource)) { Write-Step 'restic.exe has the wrong SHA-256. Do not use it.' FAIL; $fail++ }
    else { Write-Step 'restic.exe matches the pinned SHA-256' OK }
}
if (-not (Test-Path $backupScript)) { Write-Step 'Backup-CAOffsite.ps1 must sit next to this script' FAIL; $fail++ }

if ($fail -gt 0) { Write-Step "$fail check(s) failed. Fix them and run again." FAIL; exit 1 }

if (-not $Commit) {
    Write-Step "Would create $ToolsDir (SYSTEM and Administrators only) and install restic there" TODO
    Write-Step 'Would ask for the gw01 rest-server password' TODO
    Write-Step 'Would generate the restic repository password and show it once' TODO
    Write-Step "Would create event source $EventSource and rest:http://${RestHost}:$RestPort/$RestUser/ if they don't exist" TODO
    Write-Step "Would register scheduled task '$TaskName' (daily $RunAt, SYSTEM)" TODO
    exit 0
}

# ---------------------------------------------------------------- 1. tools folder
New-Item -ItemType Directory -Path $ToolsDir -Force | Out-Null
# SYSTEM (S-1-5-18) and Administrators (S-1-5-32-544) only; SIDs avoid language issues.
& icacls.exe $ToolsDir /setowner '*S-1-5-32-544' | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Step "icacls /setowner on $ToolsDir failed" FAIL; exit 1 }
& icacls.exe $ToolsDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Step "icacls on $ToolsDir failed" FAIL; exit 1 }
foreach ($d in 'logs', 'cache') { New-Item -ItemType Directory -Path (Join-Path $ToolsDir $d) -Force | Out-Null }
Write-Step "$ToolsDir is locked to SYSTEM and Administrators" OK

# ---------------------------------------------------------------- 2. restic
if (-not (Test-Path $restic)) {
    Copy-Item -Path $resticSource -Destination $restic
    # Check again after the copy: this is the file that runs as SYSTEM.
    if (-not (Test-ResticHash $restic)) { Remove-Item $restic -Force; Write-Step 'restic.exe changed while it was copied. Not installed.' FAIL; exit 1 }
}
Write-Step "restic present: $((& $restic version) -join ' ')" OK

# ---------------------------------------------------------------- 3. secrets
if (Test-Path $restPass) { Write-Step 'rest-server password already stored' OK }
else {
    $a = ConvertFrom-Secure (Read-Host -AsSecureString "Password you set for user '$RestUser' on gw01 (htpasswd)")
    $b = ConvertFrom-Secure (Read-Host -AsSecureString 'Same password again')
    if (-not $a -or $a -cne $b) { Write-Step 'Passwords empty or different. Nothing stored.' FAIL; exit 1 }
    Set-Content -Path $restPass -Value $a -NoNewline -Encoding ASCII
    Remove-Variable a, b
    Write-Step "Stored rest-server password in $restPass" OK
}

if (Test-Path $repoPass) { Write-Step 'restic repository password already stored' OK }
else {
    $secret = New-RandomSecret
    Write-Host ''
    Write-Host '  restic repository password, also the CA key (.p12) password (shown once):' -ForegroundColor Yellow
    Write-Host "  $secret" -ForegroundColor Yellow
    Write-Host '  Save it in your password manager now. Without it the CA backup cannot be opened.' -ForegroundColor Yellow
    do { $ok = Read-Host "Type SAVED once it's in your password manager" } until ($ok -ceq 'SAVED')
    Set-Content -Path $repoPass -Value $secret -NoNewline -Encoding ASCII
    Remove-Variable secret
    Clear-Host
    Write-Step "Stored repository password in $repoPass" OK
}

# ---------------------------------------------------------------- 4. event source and repository
if (-not [System.Diagnostics.EventLog]::SourceExists($EventSource)) { New-EventLog -LogName Application -Source $EventSource }
Write-Step "Event source $EventSource is ready" OK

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
        12 { Write-Step 'Repository exists but repo.pass is wrong. Put the right password from your password manager into repo.pass.' FAIL; exit 1 }
        default { Write-Step "restic could not open the repository (exit $code). Wrong rest-server password? Delete rest.pass and run again." FAIL; exit 1 }
    }
} finally { Remove-Item Env:\RESTIC_REST_PASSWORD -ErrorAction SilentlyContinue }

# ---------------------------------------------------------------- 5. scheduled task
$target = Join-Path $ToolsDir 'Backup-CAOffsite.ps1'
Copy-Item -Path $backupScript -Destination $target -Force
$taskArgs  = "-NoProfile -ExecutionPolicy Bypass -File `"$target`" -ToolsDir `"$ToolsDir`" -RestHost $RestHost -RestPort $RestPort -RestUser $RestUser"
$action    = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument $taskArgs
$trigger   = New-ScheduledTaskTrigger -Daily -At $RunAt
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings  = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Write-Step "Scheduled task '$TaskName' runs daily at $RunAt as SYSTEM" OK
Write-Host ''
Write-Step "First run now:  Start-ScheduledTask -TaskName '$TaskName'" INFO
Write-Step "Then check:     Get-EventLog -LogName Application -Source $EventSource -Newest 1 | Format-List EntryType, Message" INFO
