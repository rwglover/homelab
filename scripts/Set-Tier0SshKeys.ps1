<#
.SYNOPSIS  Lists, removes and adds the SSH keys that administrators can log on with on this server.
.DESCRIPTION
  Works on administrators_authorized_keys, which OpenSSH on Windows uses for every
  member of the local Administrators group. Run it on the server itself, in an
  elevated PowerShell. Without -Commit it only shows what would change. The old file
  is copied to C:\Temp before a change. sshd reads the file at each logon, so no
  restart is needed. Sessions that are already open stay open.
.EXAMPLE   .\Set-Tier0SshKeys.ps1                                      # list the keys
.EXAMPLE   .\Set-Tier0SshKeys.ps1 -Remove '*@OLDPC'                    # dry run, match on the key comment
.EXAMPLE   .\Set-Tier0SshKeys.ps1 -Remove 'SHA256:abc...' -Commit      # remove one exact key
.EXAMPLE   .\Set-Tier0SshKeys.ps1 -AddFile .\new.pub -Commit           # add a public key
#>
param(
    [string]$Remove,     # key comment (wildcards allowed) or an exact SHA256: fingerprint
    [string]$AddFile,    # path to one .pub file
    [string]$KeyFile = "$env:ProgramData\ssh\administrators_authorized_keys",
    [string]$LogDir  = 'C:\Temp',
    [switch]$Commit
)
$stamp = Get-Date -Format yyyyMMdd_HHmmss
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$Log = Join-Path $LogDir "Set-Tier0SshKeys_$stamp.csv"
function Write-Step($Msg, $Status) {
    $color = @{ OK='Green'; WARN='Yellow'; FAIL='Red'; INFO='Cyan' }[$Status]
    Write-Host "[$Status] $Msg" -ForegroundColor $color
    [pscustomobject]@{ Time=(Get-Date); Status=$Status; Step=$Msg } |
        Export-Csv $Log -Append -NoTypeInformation
}
function ConvertFrom-KeyLine([string]$Line) {
    # Returns nothing for blank lines, comments and anything that is not a public key.
    if ($Line -match '^\s*#') { return }
    if ($Line -notmatch '(?:^|\s)((?:ssh|ecdsa|sk)-\S+)\s+(AAAA[A-Za-z0-9+/=]+)\s*(.*)$') { return }
    $type = $Matches[1]; $blob = $Matches[2]; $comment = $Matches[3].Trim()
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $hash = $sha.ComputeHash([Convert]::FromBase64String($blob)) } catch { return } finally { $sha.Dispose() }
    [pscustomobject]@{
        Line = $Line; Type = $type; Comment = $comment
        Fingerprint = 'SHA256:' + [Convert]::ToBase64String($hash).TrimEnd('=')
    }
}

# ---------------------------------------------------------------- Read and check
$exists = Test-Path -LiteralPath $KeyFile
$lines = @(); if ($exists) {
    try { $lines = @(Get-Content -LiteralPath $KeyFile -ErrorAction Stop) }
    catch { Write-Step "Cannot read ${KeyFile}: run this in an elevated PowerShell" FAIL; exit 1 }
}
$keys = @($lines | ForEach-Object { ConvertFrom-KeyLine $_ })
Write-Step "$([Environment]::MachineName): $($keys.Count) administrator key(s) in $KeyFile" INFO
$keys | ForEach-Object { Write-Step "  $($_.Type)  $($_.Fingerprint)  $($_.Comment)" INFO }

$new = $null
if ($AddFile) {
    $found = @(Get-Content -LiteralPath $AddFile -ErrorAction SilentlyContinue | ForEach-Object { ConvertFrom-KeyLine $_ })
    if ($found.Count -ne 1) { Write-Step "$AddFile must hold exactly one public key (.pub). Nothing changed" FAIL; exit 1 }
    if ($keys.Fingerprint -ccontains $found[0].Fingerprint) { Write-Step "Already present: $($found[0].Fingerprint)" OK }
    else { $new = $found[0] }
}
$drop = @()
if ($Remove) {
    $drop = @($keys | Where-Object { $_.Fingerprint -ceq $Remove -or $_.Comment -like $Remove })
    if (-not $drop) { Write-Step "No key matches '$Remove'" WARN }
}
if ($new -and $drop.Fingerprint -ccontains $new.Fingerprint) { $drop = @() }

$drop | ForEach-Object { Write-Step "Remove: $($_.Fingerprint)  $($_.Comment)" WARN }
if ($new) { Write-Step "Add: $($new.Fingerprint)  $($new.Comment)" WARN }
if (-not $drop -and -not $new) { Write-Step 'Nothing to change' OK; exit 0 }

$left = $keys.Count - $drop.Count + [int][bool]$new
if ($left -eq 0) { Write-Step 'No keys will be left: administrators log on with a password or at the VM console' WARN }
if (-not $Commit) { Write-Step 'Dry run only. Rerun with -Commit to apply' WARN; exit 0 }

# ---------------------------------------------------------------- Apply
try {
    if ($exists) {
        $backup = Join-Path $LogDir "administrators_authorized_keys_$stamp.bak"
        Copy-Item -LiteralPath $KeyFile -Destination $backup -ErrorAction Stop
        Write-Step "Old file saved to $backup" OK
    }
    $out = @($lines | Where-Object { $_ -cnotin $drop.Line })
    if ($new) { $out += $new.Line.Trim() }
    # Writing in place keeps the file's permissions. ASCII, because sshd rejects a BOM or UTF-16.
    [IO.File]::WriteAllText($KeyFile, (($out -join "`r`n") + "`r`n"), [Text.Encoding]::ASCII)
    if (-not $exists) {
        # sshd ignores this file unless only SYSTEM and Administrators can write to it.
        icacls $KeyFile /inheritance:r /grant '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'icacls could not set the permissions' }
    }
} catch { Write-Step "Failed: $_" FAIL; exit 1 }

$after = @(Get-Content -LiteralPath $KeyFile | ForEach-Object { ConvertFrom-KeyLine $_ })
$bad = @($drop | Where-Object { $after.Fingerprint -ccontains $_.Fingerprint })
if ($bad -or $after.Count -ne $left) { Write-Step 'The file does not hold the expected keys: check it by hand' FAIL; exit 1 }
Write-Step "Done: $($after.Count) key(s) now. Log: $Log" OK
