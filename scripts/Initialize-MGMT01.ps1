<#
.SYNOPSIS  Configures MGMT01, the Tier 0 management VM, then joins it to the domain.
.EXAMPLE   .\Initialize-MGMT01.ps1            # dry run: checks and shows what would change
.EXAMPLE   .\Initialize-MGMT01.ps1 -Commit    # static IP, DNS, time zone, RSAT, rename (asks to reboot)
.EXAMPLE   .\Initialize-MGMT01.ps1 -Join      # after the reboot: joins ad.rwglover.com into the Tier0 OU
#>
param(
    [string]$NewName    = 'MGMT01',
    [string]$IPAddress  = '172.20.20.12',
    [int]   $Prefix     = 24,
    [string]$Gateway    = '172.20.20.1',
    [string]$DCAddress  = '172.20.20.10',
    [string]$DomainName = 'ad.rwglover.com',
    [string]$OUPath     = 'OU=Tier0,OU=Computers,OU=RWG,DC=ad,DC=rwglover,DC=com',
    [string]$TimeZone   = 'Mountain Standard Time',   # every lab server [decision 010]
    [switch]$Commit,
    [switch]$Join
)
$Features = 'RSAT-AD-Tools', 'GPMC', 'RSAT-DNS-Server', 'RSAT-ADCS'

$Log = "C:\Temp\Initialize-MGMT01_$(Get-Date -Format yyyyMMdd_HHmmss).csv"
New-Item -ItemType Directory -Path C:\Temp -Force | Out-Null
function Write-Step($Msg, $Status) {
    $color = @{ OK='Green'; WARN='Yellow'; FAIL='Red'; INFO='Cyan' }[$Status]
    Write-Host "[$Status] $Msg" -ForegroundColor $color
    [pscustomobject]@{ Time=(Get-Date); Status=$Status; Step=$Msg } |
        Export-Csv $Log -Append -NoTypeInformation
}
if ($Commit -and $Join) { Write-Step 'Use -Commit first, reboot, then -Join on its own' FAIL; exit 1 }

# ---------------------------------------------------------------- Pre-change checks
# Every check runs, so you see all problems at once.
$fail = 0
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')
if ($isAdmin) { Write-Step 'Running as administrator' OK } else { Write-Step 'Not running as administrator' FAIL; $fail++ }

$cs = Get-CimInstance Win32_ComputerSystem
if ($cs.PartOfDomain) { Write-Step "Already joined to $($cs.Domain)" FAIL; $fail++ } else { Write-Step 'Not yet domain-joined' OK }

$nic = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up')
if ($nic.Count -ne 1) { Write-Step "Expected 1 connected network adapter, found $($nic.Count)" FAIL; $fail++; $nic = $null }
else { $nic = $nic[0]; Write-Step "Adapter: $($nic.Name) ($($nic.InterfaceDescription))" OK }

# Network state
$ipDone = $false
if ($nic) {
    $cur = Get-NetIPAddress -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue
    $dhcp = (Get-NetIPInterface -InterfaceIndex $nic.ifIndex -AddressFamily IPv4).Dhcp
    $dns = (Get-DnsClientServerAddress -InterfaceIndex $nic.ifIndex -AddressFamily IPv4).ServerAddresses
    $ipDone = ($cur.IPAddress -contains $IPAddress) -and $dhcp -eq 'Disabled' -and (@($dns) -join ',') -eq $DCAddress
    if ($ipDone) { Write-Step "Static IP $IPAddress/$Prefix with DNS $DCAddress already set" OK }
    else {
        Write-Step "Network now: $($cur.IPAddress -join ', ') (DHCP $dhcp), DNS $($dns -join ', ')" INFO
        if (Test-Connection $IPAddress -Count 2 -Quiet) { Write-Step "$IPAddress answers ping: something else already uses it" FAIL; $fail++ }
        else { Write-Step "$IPAddress is not answering ping (looks free)" OK }
    }
}

$tzDone = (Get-TimeZone).Id -eq $TimeZone
Write-Step "Time zone: $((Get-TimeZone).Id)" $(if ($tzDone) { 'OK' } else { 'INFO' })

$missing = @(Get-WindowsFeature $Features | Where-Object { -not $_.Installed } | ForEach-Object Name)
if ($missing) { Write-Step "Features to install: $($missing -join ', ')" INFO } else { Write-Step 'RSAT features installed' OK }

$ssh = Get-WindowsCapability -Online -Name 'OpenSSH.Client*'
if ($ssh.State -eq 'Installed') { Write-Step 'OpenSSH client installed' OK }
else { Write-Step "OpenSSH client is $($ssh.State): install it with Add-WindowsCapability (needs internet or FoD media)" WARN }

$nameDone = $env:COMPUTERNAME -eq $NewName
Write-Step "Computer name: $env:COMPUTERNAME" $(if ($nameDone) { 'OK' } else { 'INFO' })

# Join readiness only matters once the network is set
if ($Join -or $ipDone) {
    if (-not $ipDone) { Write-Step 'Static IP and DNS are not set yet: run -Commit first' FAIL; $fail++ }
    if (-not $nameDone) { Write-Step "Name is not $NewName yet: run -Commit and reboot first" FAIL; $fail++ }
    try {
        Resolve-DnsName "_ldap._tcp.dc._msdcs.$DomainName" -Type SRV -ErrorAction Stop | Out-Null
        Write-Step "Domain controller SRV record found for $DomainName" OK
    } catch { Write-Step "Cannot locate a DC for $DomainName through DNS" FAIL; $fail++ }
}

if ($fail) { Write-Step "$fail check(s) failed. Nothing changed. Log: $Log" FAIL; exit 1 }

if (-not $Commit -and -not $Join) {
    Write-Step 'Dry run only. Rerun with -Commit to apply, then reboot and rerun with -Join' WARN
    exit 0
}

# ---------------------------------------------------------------- -Commit: network, time zone, RSAT, rename
if ($Commit) {
    if (-not $ipDone) {
        Write-Step "Setting static IP $IPAddress/$Prefix, gateway $Gateway, DNS $DCAddress" INFO
        Set-NetIPInterface -InterfaceIndex $nic.ifIndex -Dhcp Disabled
        Get-NetIPAddress -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Remove-NetIPAddress -Confirm:$false
        Get-NetRoute -InterfaceIndex $nic.ifIndex -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
            Remove-NetRoute -Confirm:$false
        New-NetIPAddress -InterfaceIndex $nic.ifIndex -IPAddress $IPAddress -PrefixLength $Prefix -DefaultGateway $Gateway | Out-Null
        Set-DnsClientServerAddress -InterfaceIndex $nic.ifIndex -ServerAddresses $DCAddress
        Write-Step 'Static IP set' OK
    }
    if (-not $tzDone) { Set-TimeZone -Id $TimeZone; Write-Step "Time zone set to $TimeZone" OK }
    if ($missing) {
        Write-Step "Installing $($missing -join ', ')" INFO
        $r = Install-WindowsFeature $missing -IncludeAllSubFeature
        if ($r.Success) { Write-Step 'RSAT features installed' OK } else { Write-Step 'Feature install failed' FAIL; exit 1 }
    }
    try {
        Resolve-DnsName "_ldap._tcp.dc._msdcs.$DomainName" -Type SRV -ErrorAction Stop | Out-Null
        Write-Step "DC found through DNS on the new address" OK
    } catch { Write-Step "Cannot reach DNS on $DCAddress from the new address: check before -Join" WARN }
    if (-not $nameDone) {
        Rename-Computer -NewName $NewName -Force
        Write-Step "Renamed to $NewName. Reboot, then rerun with -Join. Log: $Log" WARN
        if ((Read-Host 'Reboot now? (y/n)') -eq 'y') { Restart-Computer -Force }
    } else { Write-Step "Done. Next: rerun with -Join. Log: $Log" OK }
    exit 0
}

# ---------------------------------------------------------------- -Join: domain join into the Tier0 OU
Write-Step "Joining $DomainName into $OUPath. Enter t0-rglover@$DomainName when asked." INFO
$cred = Get-Credential -Message "Tier 0 account to join $NewName to $DomainName" -UserName "t0-rglover@$DomainName"
Add-Computer -DomainName $DomainName -OUPath $OUPath -Credential $cred -ErrorAction Stop
Write-Step "Joined $DomainName. Restarting. Sign in as t0-rglover after the reboot. Log: $Log" OK
Restart-Computer -Force
