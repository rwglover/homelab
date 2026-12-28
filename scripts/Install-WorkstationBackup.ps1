#Requires -RunAsAdministrator
<#
.SYNOPSIS  Sets up RWGCMD01's daily off-site backup (files and GitHub mirrors) to gw01.
.DESCRIPTION
  Dry run by default: checks only, changes nothing. With -Commit it:
    1. creates C:\Tools\restic, readable by SYSTEM and Administrators only
    2. downloads restic (pinned version, SHA-256 checked)
    3. asks for the rest-server password you set on gw01 and a read-only GitHub
       token, and generates the restic repository password (shown once: save it
       in your password manager)
    4. writes paths.txt, repos.txt and excludes.txt (an existing file is kept,
       so your edits survive a re-run)
    5. creates the RWG-Backup event source and the repository on gw01
    6. copies Backup-WorkstationOffsite.ps1 into C:\Tools\restic and registers
       the "RWG Workstation Backup" task (daily, as SYSTEM; a missed run starts
       at the next chance)
  Safe to re-run: each step skips what is already done.

  Before you run it: user rwgcmd01 exists on gw01 (cloud/gw01/README.md), Git for
  Windows is installed for all users, and you have a fine-grained GitHub token
  with Contents: Read-only on the repos below.
.EXAMPLE   .\Install-WorkstationBackup.ps1            # dry run: checks only
.EXAMPLE   .\Install-WorkstationBackup.ps1 -Commit    # sets everything up
#>

param(
    # Run this from your own account: the default folders come from its profile.
    [string[]]$Paths = @(
        [Environment]::GetFolderPath('MyDocuments'),
        [Environment]::GetFolderPath('Desktop'),
        (Join-Path $env:USERPROFILE '.ssh'),
        'C:\Admin',
        'D:\repos'
    ),
    [string[]]$Repos = @('rwglover/homelab', 'rwglover/rwglover.com', 'rwglover/dev-applications'),
    [string]$ToolsDir = 'C:\Tools\restic',
    [string]$RestHost = '172.20.98.2',
    [int]   $RestPort = 8000,
    [string]$RestUser = 'rwgcmd01',
    [string]$RunAt    = '12:30',
    [int]   $MaxGB    = 8,
    [switch]$Commit
)

$ErrorActionPreference = 'Stop'
$TaskName      = 'RWG Workstation Backup'
$EventSource   = 'RWG-Backup'
$ResticVersion = '0.20.0'
$ResticSha256  = 'bba9061c3dce081701ab353ec8cb73a78be73b71a538aad560f2d1067602b7fe'
$ResticUrl     = "https://github.com/restic/restic/releases/download/v$ResticVersion/restic_${ResticVersion}_windows_amd64.zip"

$restic   = Join-Path $ToolsDir 'restic.exe'
$repoPass = Join-Path $ToolsDir 'repo.pass'
$restPass = Join-Path $ToolsDir 'rest.pass'
$ghToken  = Join-Path $ToolsDir 'github.token'
$fail = 0

# Rebuildable or huge; gw01's backup volume is only 40 GB.
$excludeList = @('node_modules', '.venv', '__pycache__', '*.iso', '*.vhd', '*.vhdx', '*.wim', '*.vma.zst', 'Thumbs.db', 'desktop.ini')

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
$found = @()
foreach ($p in $Paths) {
    if (Test-Path -LiteralPath $p) { $found += $p; Write-Step "Will back up $p" OK }
    else { Write-Step "$p not found, so it is left out" WARN }
}
if ($found.Count -eq 0) { Write-Step 'None of the folders exist' FAIL; $fail++ }

if ($found | Where-Object { $_ -like '*\OneDrive*' }) {
    Write-Step 'A folder is inside OneDrive. Files that are online-only may not be readable by the backup: right-click it in Explorer > Always keep on this device.' WARN
}

# Rough size, using the same exclusions as the backup.
$sum = 0
foreach ($p in $found) {
    $files = Get-ChildItem -LiteralPath $p -Recurse -File -Force -ErrorAction SilentlyContinue | Where-Object {
        $_.Length -le 500MB -and
        $_.FullName -notmatch '\\(node_modules|\.venv|__pycache__)\\' -and
        $_.Extension -notin '.iso', '.vhd', '.vhdx', '.wim'
    }
    $sum += ($files | Measure-Object -Property Length -Sum).Sum
}
$gb = [math]::Round($sum / 1GB, 2)
if ($gb -gt $MaxGB) {
    Write-Step "The folders hold $gb GB, over the $MaxGB GB limit (gw01 has 40 GB for everything). Leave some out with -Paths, or raise -MaxGB on purpose." FAIL
    $fail++
} else { Write-Step "About $gb GB to back up (limit $MaxGB GB)" OK }

# The task runs as SYSTEM, so git must live where a normal user can't replace it.
$git = @("$env:ProgramFiles\Git\cmd\git.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($git) { Write-Step "git found: $git" OK }
else { Write-Step 'Git for Windows is not in Program Files. Install it for all users: winget install --id Git.Git -e --scope machine' FAIL; $fail++ }

$tcp = New-Object System.Net.Sockets.TcpClient
try {
    $wait = $tcp.BeginConnect($RestHost, $RestPort, $null, $null)
    $reachable = $wait.AsyncWaitHandle.WaitOne(5000) -and $tcp.Connected
} catch { $reachable = $false } finally { $tcp.Close() }
if ($reachable) { Write-Step "gw01 rest-server answers on ${RestHost}:$RestPort" OK }
else { Write-Step "Cannot reach ${RestHost}:$RestPort (tunnel down, fw01 rule missing, or rest-server not running)" FAIL; $fail++ }

$backupScript = Join-Path $PSScriptRoot 'Backup-WorkstationOffsite.ps1'
if (-not (Test-Path $backupScript)) { Write-Step 'Backup-WorkstationOffsite.ps1 must sit next to this script' FAIL; $fail++ }

if ($fail -gt 0) { Write-Step "$fail check(s) failed. Fix them and run again." FAIL; exit 1 }

# ---------------------------------------------------------------- 1. tools folder
if ($Commit) {
    New-Item -ItemType Directory -Path $ToolsDir -Force | Out-Null
    # SYSTEM (S-1-5-18) and Administrators (S-1-5-32-544) only; SIDs avoid language issues.
    & icacls.exe $ToolsDir /setowner '*S-1-5-32-544' | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Step "icacls /setowner on $ToolsDir failed" FAIL; exit 1 }
    & icacls.exe $ToolsDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Step "icacls on $ToolsDir failed" FAIL; exit 1 }
    foreach ($d in 'logs', 'cache', 'mirrors') { New-Item -ItemType Directory -Path (Join-Path $ToolsDir $d) -Force | Out-Null }
    Write-Step "$ToolsDir is locked to SYSTEM and Administrators" OK
} else { Write-Step "Would create $ToolsDir (SYSTEM and Administrators only)" TODO }

# ---------------------------------------------------------------- 2. restic
if (Test-Path $restic) {
    Write-Step "restic present: $((& $restic version) -join ' ')" OK
} elseif ($Commit) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    # Download and unpack inside the locked folder, so nothing can swap the file after the hash check.
    $zip = Join-Path $ToolsDir "restic_$ResticVersion.zip"
    $tmp = Join-Path $ToolsDir "restic_$ResticVersion"
    Invoke-WebRequest -Uri $ResticUrl -OutFile $zip -UseBasicParsing
    $hash = (Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $ResticSha256) { Remove-Item $zip -Force; Write-Step "restic download hash mismatch ($hash). Not installed." FAIL; exit 1 }
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    Move-Item -Path (Join-Path $tmp "restic_${ResticVersion}_windows_amd64.exe") -Destination $restic -Force
    Remove-Item $zip, $tmp -Recurse -Force
    Write-Step "Installed restic $ResticVersion (SHA-256 verified)" OK
} else { Write-Step "Would download restic $ResticVersion and check its SHA-256" TODO }

# ---------------------------------------------------------------- 3. secrets
if (Test-Path $restPass) { Write-Step 'rest-server password already stored' OK }
elseif ($Commit) {
    $a = ConvertFrom-Secure (Read-Host -AsSecureString "Password you set for user '$RestUser' on gw01 (htpasswd)")
    $b = ConvertFrom-Secure (Read-Host -AsSecureString 'Same password again')
    if (-not $a -or $a -cne $b) { Write-Step 'Passwords empty or different. Nothing stored.' FAIL; exit 1 }
    Set-Content -Path $restPass -Value $a -NoNewline -Encoding ASCII
    Remove-Variable a, b
    Write-Step "Stored rest-server password in $restPass" OK
} else { Write-Step 'Would ask for the gw01 rest-server password' TODO }

if (Test-Path $ghToken) { Write-Step 'GitHub token already stored (to replace an expired one, delete github.token and run again)' OK }
elseif ($Commit) {
    $t = (ConvertFrom-Secure (Read-Host -AsSecureString 'GitHub token (fine-grained, Contents: Read-only)')).Trim()
    if ($t -notlike 'github_pat_*') { Write-Step 'That is not a fine-grained token (they start with github_pat_). Nothing stored.' FAIL; exit 1 }
    Set-Content -Path $ghToken -Value $t -NoNewline -Encoding ASCII
    Remove-Variable t
    Write-Step "Stored GitHub token in $ghToken" OK
} else { Write-Step 'Would ask for the read-only GitHub token' TODO }

if (Test-Path $repoPass) { Write-Step 'restic repository password already stored' OK }
elseif ($Commit) {
    $secret = New-RandomSecret
    Write-Host ''
    Write-Host '  restic repository password (shown once):' -ForegroundColor Yellow
    Write-Host "  $secret" -ForegroundColor Yellow
    Write-Host '  Save it in your password manager now. Without it the off-site backups cannot be opened.' -ForegroundColor Yellow
    do { $ok = Read-Host "Type SAVED once it's in your password manager" } until ($ok -ceq 'SAVED')
    Set-Content -Path $repoPass -Value $secret -NoNewline -Encoding ASCII
    Remove-Variable secret
    Clear-Host
    Write-Step "Stored repository password in $repoPass" OK
} else { Write-Step 'Would generate the restic repository password and show it once' TODO }

# ---------------------------------------------------------------- 4. lists
# UTF-8 without BOM: restic reads excludes.txt itself and a BOM would break its first line.
$utf8 = New-Object System.Text.UTF8Encoding($false)
$lists = @{ 'paths.txt' = $found; 'repos.txt' = $Repos; 'excludes.txt' = $excludeList }
foreach ($name in $lists.Keys) {
    $file = Join-Path $ToolsDir $name
    if (Test-Path $file) { Write-Step "$name exists, kept as it is" OK }
    elseif ($Commit) { [IO.File]::WriteAllLines($file, [string[]]$lists[$name], $utf8); Write-Step "Wrote $file" OK }
    else { Write-Step "Would write $file" TODO }
}
if ($Commit) { [IO.File]::WriteAllText((Join-Path $ToolsDir 'git.path'), $git, $utf8) }

# ---------------------------------------------------------------- 5. event source and repository
if (-not $Commit) {
    Write-Step "Would create event source $EventSource and rest:http://${RestHost}:$RestPort/$RestUser/ if they don't exist" TODO
} else {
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
}

# ---------------------------------------------------------------- 6. scheduled task
if ($Commit) {
    $target = Join-Path $ToolsDir 'Backup-WorkstationOffsite.ps1'
    Copy-Item -Path $backupScript -Destination $target -Force
    $taskArgs  = "-NoProfile -ExecutionPolicy Bypass -File `"$target`" -ToolsDir `"$ToolsDir`" -RestHost $RestHost -RestPort $RestPort -RestUser $RestUser"
    $action    = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument $taskArgs
    $trigger   = New-ScheduledTaskTrigger -Daily -At $RunAt
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings  = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-Step "Scheduled task '$TaskName' runs daily at $RunAt as SYSTEM" OK
    Write-Host ''
    Write-Step "First run now:  Start-ScheduledTask -TaskName '$TaskName'" INFO
    Write-Step "Then check:     Get-EventLog -LogName Application -Source $EventSource -Newest 1 | Format-List EntryType, Message" INFO
} else { Write-Step "Would register scheduled task '$TaskName' (daily $RunAt, SYSTEM)" TODO }
