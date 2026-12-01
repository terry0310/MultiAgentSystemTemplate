# guest-agent.ps1 - runs inside the Windows guest. vm-ui.ps1 starts it through vmrun and vm-agent.cmd.
#
# The job is read from \\vmware-host\Shared Folders\<Share>\jobs\<Name>\job.json, so no path or free text
# ever travels on the vmrun command line (vmrun re-quotes arguments, and powershell -File loses a backslash
# of a UNC path given on its command line).
#
#   deploy   mirror <share>\builds\<build> to C:\vm-builds\<build>              (job: build)
#   launch   start C:\vm-builds\<build>\<exe> on the interactive desktop        (job: build, exe)
#   run      run C:\vm-tools\ui-input-windows.ps1 with the job's steps; copy the run folder
#            to <share>\results\<Name>                                          (job: processName, steps)
param(
  [Parameter(Mandatory = $true)][ValidateSet('deploy', 'launch', 'run')][string]$Action,
  [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_.-]+$')][string]$Share,
  [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_.-]+$')][string]$Name
)

$ErrorActionPreference = 'Stop'
$shareRoot = "\\vmware-host\Shared Folders\$Share"
$builds = 'C:\vm-builds'
$results = 'C:\vm-results'
$job = Get-Content -LiteralPath (Join-Path $shareRoot "jobs\$Name\job.json") -Raw | ConvertFrom-Json

function Test-SafeName([string]$Value) { return $Value -match '^[A-Za-z0-9_.-]+$' }

switch ($Action) {
  'deploy' {
    if (-not (Test-SafeName $job.build)) { 'ABORT: bad build name'; exit 2 }
    & robocopy (Join-Path $shareRoot "builds\$($job.build)") (Join-Path $builds $job.build) /MIR /NP /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
    if ($LASTEXITCODE -ge 8) { exit 1 }
    exit 0
  }
  'launch' {
    if (-not (Test-SafeName $job.build) -or -not (Test-SafeName $job.exe)) { 'ABORT: bad build or exe name'; exit 2 }
    $dir = Join-Path $builds $job.build
    Start-Process -FilePath (Join-Path $dir $job.exe) -WorkingDirectory $dir
    exit 0
  }
  'run' {
    if (-not (Test-SafeName $job.processName)) { 'ABORT: bad process name'; exit 2 }
    $out = Join-Path $results $Name
    New-Item -ItemType Directory -Force -Path $out | Out-Null
    $steps = @($job.steps | ForEach-Object { [string]$_ })
    $ErrorActionPreference = 'Continue'
    & 'C:\vm-tools\ui-input-windows.ps1' -ProcessName $job.processName -OutRoot $results -OutDir $out @steps *>&1 |
      ForEach-Object { "$_" } | Out-File -LiteralPath (Join-Path $out 'runner.log') -Encoding utf8
    $rc = $LASTEXITCODE
    if ((Get-Content -LiteralPath (Join-Path $out 'runner.log') -Raw) -match '(?m)^ABORT') { $rc = 3 }
    & robocopy $out (Join-Path $shareRoot "results\$Name") /E /NP /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
    exit $rc
  }
}
