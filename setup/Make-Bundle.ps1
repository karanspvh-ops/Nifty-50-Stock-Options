<#
  Make-Bundle.ps1 - packs the Nifty 50 Options platform into the "One Time Setup" folder.

  Run it on the PC that has the latest data (double-click "Update Bundle (run on old PC).bat"),
  close the backend first, then copy the whole "One Time Setup" folder to the new laptop and
  double-click "Setup.bat" there.

  The bundle holds: the code (with git history), config.json (Zerodha + Cloudflare keys),
  both databases, the Claude chat + memory, and the exact Python package list.
  It is NOT for sharing: it contains your API keys.
#>
param(
  [string]$ProjectDir,
  [string]$OutDir
)
$ErrorActionPreference = 'Stop'

function Step($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor Cyan }

# ---- where is the project? (run from the repo's setup\ folder or from "One Time Setup\files") ----
if (-not $ProjectDir) {
  $parent = Split-Path $PSScriptRoot -Parent
  if (Test-Path (Join-Path $parent 'backend\main.py')) { $ProjectDir = $parent }
  elseif (Test-Path (Join-Path $PSScriptRoot 'source.json')) {
    $ProjectDir = (Get-Content (Join-Path $PSScriptRoot 'source.json') -Raw | ConvertFrom-Json).project
  }
}
if (-not $ProjectDir -or -not (Test-Path (Join-Path $ProjectDir 'backend\main.py'))) {
  throw "Can't find the project folder. Run this from the project's setup folder."
}
$ProjectDir = (Resolve-Path $ProjectDir).Path
if (-not $OutDir) {
  if ((Split-Path $PSScriptRoot -Leaf) -eq 'files' -and (Test-Path (Join-Path $PSScriptRoot 'source.json'))) {
    $OutDir = Split-Path $PSScriptRoot -Parent
  } else {
    $OutDir = Join-Path (Split-Path $ProjectDir -Parent) 'One Time Setup'
  }
}
$Py = Join-Path $ProjectDir '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) { throw "No Python environment at $Py" }
$Helper = Join-Path $ProjectDir 'setup\setup_helper.py'
$cfgPath = Join-Path $ProjectDir 'config.json'
$DataDir = 'C:\SPVH-Trading-Data'
if (Test-Path $cfgPath) {
  $d = & $Py $Helper get-config $cfgPath data_dir
  if ($d) { $DataDir = $d.Trim() }
}

Write-Host "Nifty 50 Options - build the One Time Setup bundle" -ForegroundColor Green
Write-Host "  Project : $ProjectDir"
Write-Host "  Data    : $DataDir"
Write-Host "  Output  : $OutDir"

# ---- the backend should be closed so the snapshot is the final state ----
$busy = Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue
if ($busy) {
  Write-Host ""
  Write-Host "The backend is still running. Close the 'Trading Backend' window first so the" -ForegroundColor Yellow
  Write-Host "bundle has the final data (anything it saves after the snapshot would be left behind)." -ForegroundColor Yellow
  $a = Read-Host "Type C to continue anyway, anything else to stop"
  if ($a -ne 'C' -and $a -ne 'c') { Write-Host "Stopped. Nothing was changed."; exit 1 }
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$stage = Join-Path $env:TEMP "nifty-bundle-$stamp"
$appStage = Join-Path $stage 'app\Nifty 50 Stock Options'
New-Item -ItemType Directory -Force -Path $appStage, (Join-Path $stage 'data'), (Join-Path $stage 'claude') | Out-Null

try {
  Step "1/5 Copying the code (with git history and settings)"
  $xd = @((Join-Path $ProjectDir '.venv'), (Join-Path $ProjectDir 'frontend\node_modules'),
          (Join-Path $ProjectDir 'frontend\dist'), (Join-Path $ProjectDir '.pytest_cache'), '__pycache__')
  robocopy $ProjectDir $appStage /E /COPY:DAT /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD @xd /XF '*.moved-out-of-onedrive' 'nifty_options.db-wal' 'nifty_options.db-shm' | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "Copying the code failed (robocopy code $LASTEXITCODE)" }
  $LASTEXITCODE = 0
  & $Py -m pip freeze | Set-Content -Encoding ascii (Join-Path $stage 'requirements-lock.txt')

  Step "2/5 Copying the databases (consistent snapshot, verified)"
  & $Py $Helper backup-dbs $DataDir (Join-Path $stage 'data')
  if ($LASTEXITCODE -ne 0) { throw "Database copy failed" }

  Step "3/5 Copying the Claude chat and memory"
  $claudeDir = (& $Py $Helper claude-dir $ProjectDir).Trim()
  $claudeSrc = Join-Path $env:USERPROFILE ".claude\projects\$claudeDir"
  if (Test-Path $claudeSrc) {
    robocopy $claudeSrc (Join-Path $stage 'claude') /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying the Claude chat failed" }
    $LASTEXITCODE = 0
    Write-Host "  copied from $claudeSrc"
  } else { Write-Host "  no Claude chat found for this project (skipped)" }

  $ErrorActionPreference = 'Continue'   # git may print to stderr; that must not abort the build
  $head = (git -C $ProjectDir rev-parse --short HEAD 2>$null)
  $branch = (git -C $ProjectDir rev-parse --abbrev-ref HEAD 2>$null)
  $ErrorActionPreference = 'Stop'
  [ordered]@{
    created = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'); source_pc = $env:COMPUTERNAME
    source_project = $ProjectDir; source_data_dir = $DataDir; git_branch = "$branch"; git_head = "$head"
  } | ConvertTo-Json | Set-Content -Encoding ascii (Join-Path $stage 'manifest.json')

  Step "4/5 Compressing (a few minutes for ~1 GB of data)"
  $files = Join-Path $OutDir 'files'
  New-Item -ItemType Directory -Force -Path $files | Out-Null
  $zipTmp = Join-Path $files 'nifty-platform.zip.partial'
  if (Test-Path $zipTmp) { Remove-Item $zipTmp -Force }
  & "$env:SystemRoot\System32\tar.exe" -c --format zip -f $zipTmp -C $stage app data claude manifest.json requirements-lock.txt
  if ($LASTEXITCODE -ne 0) { throw "Compressing failed (tar code $LASTEXITCODE)" }
  Move-Item $zipTmp (Join-Path $files 'nifty-platform.zip') -Force

  Step "5/5 Writing the setup files"
  foreach ($f in 'Setup.ps1', 'Make-Bundle.ps1', 'setup_helper.py') {
    Copy-Item (Join-Path $ProjectDir "setup\$f") (Join-Path $files $f) -Force
  }
  @{ project = $ProjectDir } | ConvertTo-Json | Set-Content -Encoding ascii (Join-Path $files 'source.json')
  $bat = "@echo off`r`ntitle Nifty 50 Options - One Time Setup`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0files\Setup.ps1`"`r`necho.`r`npause`r`n"
  Set-Content -Encoding ascii -Path (Join-Path $OutDir 'Setup.bat') -Value $bat -NoNewline
  $bat2 = "@echo off`r`ntitle Nifty 50 Options - Update the bundle`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0files\Make-Bundle.ps1`"`r`necho.`r`npause`r`n"
  Set-Content -Encoding ascii -Path (Join-Path $OutDir 'Update Bundle (run on old PC).bat') -Value $bat2 -NoNewline
  Copy-Item (Join-Path $ProjectDir 'setup\READ ME FIRST.txt') (Join-Path $OutDir 'READ ME FIRST.txt') -Force

  $zip = Get-Item (Join-Path $files 'nifty-platform.zip')
  Write-Host ""
  Write-Host ("Done. Bundle: {0:N0} MB, made {1}" -f ($zip.Length / 1MB), (Get-Date -Format 'dd MMM HH:mm')) -ForegroundColor Green
  Write-Host "Copy the whole folder to the new laptop and double-click Setup.bat:"
  Write-Host "  $OutDir"
}
finally {
  if (Test-Path $stage) { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }
}
