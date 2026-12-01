# vm-ui.ps1 - runs UI checks inside a VMware Workstation Windows guest, so they work while the host
# monitor is off and never move the operator's mouse or take the host foreground.
#
# Optional runner for the UI workflow (.ai-collab/UI-POLICY.md). Bind it per project in RUNBOOK.md.
# Host: Windows + VMware Workstation (vmrun). Guest: Windows with VMware Tools, a shared folder, automatic
# sign-in and no lock screen. Setup checklist: RUNBOOK.md "Optional VM runner".
#
# Usage:
#   powershell -NoProfile -File scripts/vm/vm-ui.ps1 <action> [-Config <json>] [options] [steps...]
#
#   status                       environment gate: VM running, Tools running, guest user signed in and
#                                unlocked, guest resolution as configured, guest screen not blank.
#                                Prints "ENV OK" (exit 0) or "BLOCKED-ENV: <reasons>" (exit 4).
#   sync                         copy scripts/vm/guest/* and scripts/ui-input-windows.ps1 to the guest
#   deploy -Build <name> [-BuildDir <host dir>]
#                                copy a build to <hostShare>\builds\<name> (when -BuildDir is given) and
#                                then to the guest's local disk
#   launch -Build <name>         start <exe> from that build on the guest's interactive desktop
#   run -Name <run> steps...     run scripts/ui-input-windows.ps1 steps inside the guest; screenshots and
#                                runner.log land in <hostShare>\results\<run>
#   capture -Name <name>         save the whole guest screen to <hostShare>\results\captures\<name>.png
#   close -Name <run>            ask the app instance to close (CloseMainWindow, never kill)
#
# Config (default scripts/vm/vm-ui.config.json, ignored by git; see vm-ui.config.example.json):
#   vmrun, vmx, guestUser, guestPasswordEnv, hostShare, shareName, processName, exe, expectedResolution
#
# The guest password is read from the environment variable named by guestPasswordEnv (process scope,
# then the user scope in the registry). It is passed to vmrun on its command line and never printed.
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet('status', 'sync', 'deploy', 'launch', 'run', 'capture', 'close')][string]$Action,
  [string]$Config = '',
  [string]$Build = '',
  [string]$BuildDir = '',
  [string]$Name = '',
  [Parameter(ValueFromRemainingArguments = $true)][string[]]$Steps
)

$ErrorActionPreference = 'Stop'
$namePattern = '^[A-Za-z0-9_.-]+$'
# Windows PowerShell 5.1 leaves $PSScriptRoot empty inside param() defaults.
if (-not $Config) { $Config = Join-Path $PSScriptRoot 'vm-ui.config.json' }

if (-not (Test-Path -LiteralPath $Config)) { "ABORT: config not found: $Config"; exit 2 }
$cfg = Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json
foreach ($key in 'vmrun', 'vmx', 'guestUser', 'guestPasswordEnv', 'hostShare', 'shareName', 'processName', 'exe') {
  if (-not $cfg.$key) { "ABORT: config is missing '$key'"; exit 2 }
}
if ($cfg.shareName -notmatch $namePattern) { 'ABORT: shareName may use letters, digits, _ . - only'; exit 2 }
foreach ($pair in @(@('Build', $Build), @('Name', $Name))) {
  if ($pair[1] -and $pair[1] -notmatch $namePattern) { "ABORT: -$($pair[0]) may use letters, digits, _ . - only"; exit 2 }
}

$password = [Environment]::GetEnvironmentVariable($cfg.guestPasswordEnv, 'Process')
if (-not $password) { $password = [Environment]::GetEnvironmentVariable($cfg.guestPasswordEnv, 'User') }
if (-not $password) { "ABORT: environment variable $($cfg.guestPasswordEnv) is empty (the guest rejects blank passwords)"; exit 2 }

$guestShare = "\\vmware-host\Shared Folders\$($cfg.shareName)"
$agent = 'C:\vm-tools\vm-agent.cmd'
foreach ($sub in 'tools', 'builds', 'jobs', 'results') {
  New-Item -ItemType Directory -Force -Path (Join-Path $cfg.hostShare $sub) | Out-Null
}

function Invoke-Vmrun([string[]]$VmArgs, [switch]$Guest) {
  $all = @('-T', 'ws')
  if ($Guest) { $all += @('-gu', $cfg.guestUser, '-gp', $password) }
  $all += $VmArgs
  # Windows PowerShell 5.1 turns native stderr into error records; keep them as text here.
  $ErrorActionPreference = 'Continue'
  $out = & $cfg.vmrun @all 2>&1 | ForEach-Object { "$_" }
  return [pscustomobject]@{ Code = $LASTEXITCODE; Output = ($out | Out-String).Trim() }
}

function Invoke-Agent([string]$AgentAction, [string]$JobName, [switch]$Interactive) {
  $vmArgs = @('runProgramInGuest', $cfg.vmx)
  if ($Interactive) { $vmArgs += @('-activeWindow', '-interactive') }
  $vmArgs += @($agent, $AgentAction, $cfg.shareName, $JobName)
  return Invoke-Vmrun $vmArgs -Guest
}

function Write-Job([string]$JobName, [hashtable]$Job) {
  $dir = Join-Path $cfg.hostShare "jobs\$JobName"
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  ConvertTo-Json -InputObject $Job -Depth 4 | Set-Content -LiteralPath (Join-Path $dir 'job.json') -Encoding UTF8
}

function Measure-Capture([string]$Path) {
  Add-Type -AssemblyName System.Drawing
  $bmp = [System.Drawing.Bitmap]::FromFile($Path)
  try {
    $white = 0; $total = 0; $colors = @{}
    for ($y = 0; $y -lt $bmp.Height; $y += 12) {
      for ($x = 0; $x -lt $bmp.Width; $x += 12) {
        $c = $bmp.GetPixel($x, $y); $total++
        if ($c.R -ge 250 -and $c.G -ge 250 -and $c.B -ge 250) { $white++ }
        $colors[$c.ToArgb()] = 1
      }
    }
    return [pscustomobject]@{ Size = "$($bmp.Width)x$($bmp.Height)"; White = $white / $total; Colors = $colors.Count }
  } finally { $bmp.Dispose() }
}

function Save-Capture([string]$CaptureName) {
  $dir = Join-Path $cfg.hostShare 'results\captures'
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $png = Join-Path $dir "$CaptureName.png"
  $r = Invoke-Vmrun @('captureScreen', $cfg.vmx, $png) -Guest
  if ($r.Code -ne 0 -or -not (Test-Path -LiteralPath $png)) { return $null }
  $m = Measure-Capture $png
  $m | Add-Member -NotePropertyName Path -NotePropertyValue $png
  return $m
}

function Assert-Name { if (-not $Name) { "ABORT: $Action needs -Name"; exit 2 } }
function Assert-Build { if (-not $Build) { "ABORT: $Action needs -Build"; exit 2 } }

switch ($Action) {
  'status' {
    $reasons = @()
    $list = Invoke-Vmrun @('list')
    $running = ($list.Output -split "`r?`n" | Where-Object { $_.Trim() -ieq $cfg.vmx }).Count -gt 0
    if (-not $running) { "BLOCKED-ENV: vm-not-running ($($cfg.vmx))"; exit 4 }
    $tools = Invoke-Vmrun @('checkToolsState', $cfg.vmx)
    if ($tools.Output -notmatch 'running') { "BLOCKED-ENV: vmware-tools-$($tools.Output)"; exit 4 }
    $procs = Invoke-Vmrun @('listProcessesInGuest', $cfg.vmx) -Guest
    if ($procs.Code -ne 0) { "BLOCKED-ENV: guest-login-failed ($($procs.Output))"; exit 4 }
    $userSuffix = '\' + $cfg.guestUser
    $explorer = $procs.Output -split "`r?`n" | Where-Object { $_ -match 'cmd=explorer\.exe' -and $_ -match [regex]::Escape($userSuffix) }
    if (-not $explorer) { $reasons += 'guest-user-not-signed-in' }
    if ($procs.Output -match 'cmd=LogonUI\.exe') { $reasons += 'guest-locked-or-at-sign-in-screen' }
    $appCount = ($procs.Output -split "`r?`n" | Where-Object { $_ -match ('cmd=' + [regex]::Escape($cfg.exe) + '$') }).Count
    $cap = Save-Capture 'status'
    if (-not $cap) { $reasons += 'capture-failed' }
    else {
      if ($cfg.expectedResolution -and $cap.Size -ne $cfg.expectedResolution) { $reasons += "resolution-$($cap.Size)-expected-$($cfg.expectedResolution)" }
      if ($cap.White -ge 0.98 -or $cap.Colors -le 2) { $reasons += 'guest-screen-blank' }
    }
    $detail = if ($cap) { 'screen={0} white={1:P1} colors={2} appInstances={3}' -f $cap.Size, $cap.White, $cap.Colors, $appCount } else { "appInstances=$appCount" }
    if ($reasons.Count) { "BLOCKED-ENV: $($reasons -join ', ') | $detail"; exit 4 }
    "ENV OK | $detail"
    exit 0
  }
  'sync' {
    $toolsDir = Join-Path $cfg.hostShare 'tools'
    Copy-Item -Path (Join-Path $PSScriptRoot 'guest\*') -Destination $toolsDir -Force
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot '..\ui-input-windows.ps1') -Destination $toolsDir -Force
    $r = Invoke-Vmrun @('runProgramInGuest', $cfg.vmx, "$guestShare\tools\sync-tools.cmd", $cfg.shareName) -Guest
    $log = Join-Path $cfg.hostShare 'results\sync-tools.log'
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log | Select-Object -Last 6 }
    if ($r.Code -ne 0) { "FAIL sync: $($r.Output)"; exit 1 }
    'OK sync'
  }
  'deploy' {
    Assert-Build
    $target = Join-Path $cfg.hostShare "builds\$Build"
    if ($BuildDir) {
      $src = (Resolve-Path -LiteralPath $BuildDir).Path.TrimEnd('\')
      if ($src -ine $target.TrimEnd('\')) {
        & robocopy $src $target /MIR /NP /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
        if ($LASTEXITCODE -ge 8) { "FAIL deploy: robocopy to host share exited $LASTEXITCODE"; exit 1 }
      }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $target $cfg.exe))) { "ABORT: $($cfg.exe) not found in $target"; exit 2 }
    Write-Job "deploy-$Build" @{ build = $Build }
    $r = Invoke-Agent 'deploy' "deploy-$Build"
    if ($r.Code -ne 0) { "FAIL deploy: $($r.Output)"; exit 1 }
    "OK deploy $Build"
  }
  'launch' {
    Assert-Build
    Write-Job "launch-$Build" @{ build = $Build; exe = $cfg.exe }
    $r = Invoke-Agent 'launch' "launch-$Build" -Interactive
    if ($r.Code -ne 0) { "FAIL launch: $($r.Output)"; exit 1 }
    "OK launch $Build"
  }
  { $_ -in 'run', 'close' } {
    Assert-Name
    $jobSteps = if ($Action -eq 'close') { @('close') } else { @($Steps) }
    if (-not $jobSteps.Count) { 'ABORT: run needs at least one step'; exit 2 }
    Write-Job $Name @{ processName = $cfg.processName; steps = $jobSteps }
    $r = Invoke-Agent 'run' $Name -Interactive
    $log = Join-Path $cfg.hostShare "results\$Name\runner.log"
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log }
    if ($r.Code -ne 0) { "FAIL $Action (guest exit): $($r.Output)"; exit 1 }
  }
  'capture' {
    Assert-Name
    $cap = Save-Capture $Name
    if (-not $cap) { 'FAIL capture'; exit 1 }
    'OK capture {0} screen={1} white={2:P1} colors={3}' -f $cap.Path, $cap.Size, $cap.White, $cap.Colors
  }
}
