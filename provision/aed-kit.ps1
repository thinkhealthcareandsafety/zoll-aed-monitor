<#
 AED Monitor: prepare new Pis automatically.   Windows PowerShell.   (copies files only; it never formats or erases a drive)

   .\aed-kit.ps1 init       ONCE: makes the folder my-kit (keys, Wi-Fi, site settings) from the template in kit\
   .\aed-kit.ps1 copy       for EVERY new drive: copies my-kit onto the drive named "bootfs"
   .\aed-kit.ps1 copy -Drive E:     the same, when you name the drive yourself
   .\aed-kit.ps1 copy -Token aede_...  -Site "Lobby"     also link this Pi to AED Central (code: Configuration > cabinet > Create enrolment code)

 Order for a new Pi:  write Raspberry Pi OS Lite (32-bit) to the drive  ->  .\aed-kit.ps1 copy  ->  eject, plug into the Pi, power on.
 After about 10 minutes the Pi has its own name, the AED Monitor program, and is on Tailscale. See README.md.
#>
param(
  [Parameter(Position = 0)][string]$Command = 'help',
  [string]$Drive = '',
  [string]$Token = '',
  [string]$Site = '',
  [string]$Location = '',
  [switch]$Force
)
$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
$Template = Join-Path $Here 'kit'
$Kit = Join-Path $Here 'my-kit'
$Keys = Join-Path $Here 'my-kit-keys'
$Utf8 = New-Object System.Text.UTF8Encoding $false     # no byte-order mark: cloud-init and Python would choke on one

function Write-Text($path, $text) { [System.IO.File]::WriteAllText($path, $text, $Utf8) }
function Read-Text($path) { [System.IO.File]::ReadAllText($path) }
function Ask($question, $default) {
  $a = Read-Host ($question + $(if ($default) { " [$default]" } else { '' }))
  if ([string]::IsNullOrWhiteSpace($a)) { $default } else { $a }
}

function Show-Help { Get-Content (Join-Path $PSScriptRoot 'aed-kit.ps1') -TotalCount 13 }

function Invoke-Init {
  if ((Test-Path $Kit) -and -not $Force) { throw "The folder my-kit already exists. Delete it, or run: .\aed-kit.ps1 init -Force" }
  if (Test-Path $Kit) { Remove-Item $Kit -Recurse -Force }
  Copy-Item $Template $Kit -Recurse
  New-Item -ItemType Directory -Force $Keys | Out-Null

  Write-Host "`n1/4  Keys (made now, nothing to type)"
  $team = Join-Path $Keys 'team_ssh'
  $deploy = Join-Path $Kit 'aed-kit\deploy_key'
  foreach ($k in @($team, $deploy)) { Remove-Item $k, "$k.pub" -ErrorAction SilentlyContinue }
  cmd /c "ssh-keygen -t ed25519 -N `"`" -q -f `"$team`" -C aed-team"
  cmd /c "ssh-keygen -t ed25519 -N `"`" -q -f `"$deploy`" -C aed-fleet-deploy"
  if (-not (Test-Path "$team.pub") -or -not (Test-Path "$deploy.pub")) { throw "ssh-keygen did not make the keys. Is the Windows 'OpenSSH Client' feature installed?" }
  $teamPub = (Read-Text "$team.pub").Trim()
  $deployPub = (Read-Text "$deploy.pub").Trim()
  Move-Item "$deploy.pub" (Join-Path $Keys 'fleet_deploy.pub') -Force

  Write-Host "`n2/4  Wi-Fi of the place where the Pis start (leave the name empty for cable only)"
  $ssid = Ask 'Wi-Fi name' ''
  $psk = ''; if ($ssid) { $psk = Ask 'Wi-Fi password' '' }
  $country = Ask 'Country code of the Wi-Fi (IN, MY, ...)' 'IN'
  $tz = Ask 'Time zone (Asia/Kolkata, Asia/Kuala_Lumpur, ...)' 'Asia/Kolkata'

  Write-Host "`n3/4  Site and options"
  $site = Ask 'Site name (shown in the dashboard; you can change it later)' 'AED 1'
  $loc = Ask 'Site location' ''
  $ts = Ask 'Tailscale auth key (optional, from the Tailscale admin page; Enter to skip)' ''
  $central = Ask 'AED Central address (optional, for example https://desktop-xxxx.tailnet.ts.net; Enter to skip)' ''

  # user-data
  $ud = Read-Text (Join-Path $Kit 'user-data')
  $ud = $ud.Replace('REPLACE_SSH_PUBLIC_KEY', $teamPub).Replace('REPLACE_TIMEZONE', $tz)
  Write-Text (Join-Path $Kit 'user-data') $ud
  # network-config
  $nc = Read-Text (Join-Path $Kit 'network-config')
  if ($ssid) {
    $nc = $nc.Replace('REPLACE_COUNTRY', $country).Replace('REPLACE_WIFI_NAME', $ssid).Replace('REPLACE_WIFI_PASSWORD', $psk)
  } else {
    $idx = $nc.IndexOf('  wifis:')                                   # cable only: drop the wifis block
    if ($idx -ge 0) { $nc = $nc.Substring(0, $idx) }
  }
  Write-Text (Join-Path $Kit 'network-config') $nc
  # aed-provision.json
  $pj = Join-Path $Kit 'aed-kit\aed-provision.json'
  $cfg = (Read-Text $pj) | ConvertFrom-Json
  $cfg.site.name = $site; $cfg.site.location = $loc; $cfg.tailscale.authkey = $ts
  $cfg.central.url = $central.Trim().TrimEnd('/')
  Write-Text $pj (($cfg | ConvertTo-Json -Depth 6) + "`n")

  Write-Host "`n4/4  ONE step on GitHub (once, for all Pis)"
  Write-Host "Open  https://github.com/thinkhealthcareandsafety/zoll-aed-monitor/settings/keys  ->  Add deploy key"
  Write-Host "  Title: aed-fleet     Allow write access: leave UNTICKED     Key: paste this line:`n"
  Write-Host $deployPub -ForegroundColor Yellow
  Write-Host "`nDone. The folder my-kit is ready. Keep my-kit and my-kit-keys private (they hold keys and passwords)."
  Write-Host "Your SSH login key for the Pis is  $team  (keep it safe: it is how you log in)."
}

function Invoke-Copy {
  if (-not (Test-Path $Kit)) { throw "Run '.\aed-kit.ps1 init' first." }
  $ud = Read-Text (Join-Path $Kit 'user-data')
  $nc = Read-Text (Join-Path $Kit 'network-config')
  if ($ud -match 'REPLACE_' -or $nc -match 'REPLACE_') { throw "my-kit still has REPLACE_ placeholders. Run '.\aed-kit.ps1 init -Force'." }
  if (-not (Test-Path (Join-Path $Kit 'aed-kit\deploy_key'))) { throw "my-kit has no deploy key. Run '.\aed-kit.ps1 init -Force'." }
  if ($Drive) { $root = $Drive.TrimEnd('\') + '\' }
  else {
    $vols = @(Get-Volume | Where-Object { $_.FileSystemLabel -eq 'bootfs' -and $_.DriveLetter })
    if ($vols.Count -eq 0) { throw "No drive named 'bootfs' found. Write Raspberry Pi OS to the drive first, then unplug it and plug it in again. Or use: -Drive E:" }
    if ($vols.Count -gt 1) { throw "More than one 'bootfs' drive is connected. Leave only one, or use: -Drive E:" }
    $root = "$($vols[0].DriveLetter):\"
  }
  # safety: it must look like a Raspberry Pi boot partition
  if (-not ((Test-Path (Join-Path $root 'cmdline.txt')) -and (Test-Path (Join-Path $root 'config.txt')))) { throw "$root does not look like a Raspberry Pi boot drive (no cmdline.txt and config.txt). Nothing was copied." }
  Write-Host "Copying the kit to $root ..."
  foreach ($f in 'user-data', 'network-config') { Copy-Item (Join-Path $Kit $f) (Join-Path $root $f) -Force }
  $dest = Join-Path $root 'aed-kit'
  New-Item -ItemType Directory -Force $dest | Out-Null
  Get-ChildItem (Join-Path $Kit 'aed-kit') -File | ForEach-Object {
    $target = Join-Path $dest $_.Name
    if ($_.Extension -eq '.sh') {      # force Unix line endings (a Windows copy of a script would not run on the Pi)
      Write-Text $target ((Read-Text $_.FullName).Replace("`r`n", "`n"))
    } else { Copy-Item $_.FullName $target -Force }
  }
  # per drive: this cabinet's enrolment code and name (only on the drive, never stored in my-kit)
  if ($Token -or $Site -or $Location) {
    $pj = Join-Path $dest 'aed-provision.json'
    $cfg = (Read-Text $pj) | ConvertFrom-Json
    if ($Site) { $cfg.site.name = $Site }
    if ($Location) { $cfg.site.location = $Location }
    if ($Token) {
      if (-not $cfg.central) { $cfg | Add-Member -NotePropertyName central -NotePropertyValue ([pscustomobject]@{ url = ''; enrollment_token = '' }) }
      if (-not $cfg.central.url) { throw "my-kit has no AED Central address. Run '.\aed-kit.ps1 init -Force' and enter it, or add central.url to my-kit\aed-kit\aed-provision.json." }
      $cfg.central.enrollment_token = $Token.Trim()
      Write-Host "This Pi will link itself to $($cfg.central.url) on its first start."
    }
    Write-Text $pj (($cfg | ConvertTo-Json -Depth 6) + "`n")
  }
  Write-Host "Done. Eject the drive (right-click, Eject), plug it into the Pi and power on."
  Write-Host "The Pi needs about 10 minutes and a network cable or the Wi-Fi from init. It reboots once when it is finished."
  Write-Host "To check later: put the drive back in this PC and open aed-kit\STATUS.txt and firstboot.log."
}

switch ($Command) {
  'init' { Invoke-Init }
  'copy' { Invoke-Copy }
  default { Show-Help }
}
