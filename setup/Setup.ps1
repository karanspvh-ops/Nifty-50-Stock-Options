<#
  Setup.ps1 - one-time setup of the Nifty 50 Options platform on a new Windows PC.
  Double-click "Setup.bat" next to the "files" folder; it runs this.

  What it does, asking before anything that matters:
    1. checks / installs Python 3.13, Node.js LTS, Git and GitHub CLI (via winget)
    2. unpacks the code to <Desktop>\Algo\Nifty 50 Stock Options
    3. restores the databases to C:\SPVH-Trading-Data (outside OneDrive on purpose)
    4. builds the Python environment and the frontend packages
    5. connections: Zerodha keys, Cloudflare team site, GitHub sign-in, Claude chat
    6. desktop shortcut "Nifty Trading Platform", a health check, and optionally starts it
  Safe to run again: existing folders are renamed (never deleted) before anything is replaced.
#>
param(
  [string]$InstallRoot,                 # default: <Desktop>\Algo
  [string]$DataDir = 'C:\SPVH-Trading-Data',
  [string]$ClaudeHome = (Join-Path $env:USERPROFILE '.claude'),
  [string]$Bundle = (Join-Path $PSScriptRoot 'nifty-platform.zip'),
  [switch]$Unattended,                  # take every default, ask nothing (used for testing)
  [switch]$SkipPrereqs,
  [switch]$SkipConnections,
  [switch]$SkipShortcut,
  [switch]$NoStart
)
$ErrorActionPreference = 'Stop'
$AppName = 'Nifty 50 Stock Options'
$stamp = Get-Date -Format 'yyyyMMdd-HHmm'

function Step($n, $t) { Write-Host ""; Write-Host "== [$n/9] $t" -ForegroundColor Cyan }
function Info($t) { Write-Host "  $t" }
function Good($t) { Write-Host "  OK  $t" -ForegroundColor Green }
function Warn($t) { Write-Host "  !!  $t" -ForegroundColor Yellow }
function Ask-YesNo($q, [bool]$default = $true) {
  if ($Unattended) { return $default }
  $hint = if ($default) { '[Y/n]' } else { '[y/N]' }
  while ($true) {
    $a = (Read-Host "  $q $hint").Trim().ToLower()
    if ($a -eq '') { return $default }
    if ($a -in 'y', 'yes') { return $true }
    if ($a -in 'n', 'no') { return $false }
  }
}
function Ask-Text($q, $default) {
  if ($Unattended) { return $default }
  $a = Read-Host "  $q [$default]"
  if ([string]::IsNullOrWhiteSpace($a)) { return $default } else { return $a.Trim() }
}
function Refresh-Path {
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
# Windows PowerShell 5.1 turns a native program's stderr into a terminating error when
# $ErrorActionPreference is Stop; run git/gh/winget/npm through this instead.
function Quiet([scriptblock]$b) {
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { & $b } finally { $ErrorActionPreference = $old }
}
function Move-Aside($path) {
  $old = "$path (old $stamp)"
  Rename-Item -LiteralPath $path -NewName (Split-Path $old -Leaf)
  Warn "Existing folder kept as: $old"
}
function Find-Python {
  foreach ($c in @(@('py', '-3.13'), @('py', '-3.14'), @('py', '-3.12'), @('python'))) {
    $exe = $c[0]; $rest = @($c | Select-Object -Skip 1)
    if (-not (Has $exe)) { continue }
    try {
      $v = & $exe @rest -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
      if ($LASTEXITCODE -eq 0 -and $v -and [version]$v -ge [version]'3.11') { return , $c }
    } catch { }
  }
  return $null
}
function Winget-Install($id, $label) {
  if (-not (Has 'winget')) {
    Warn "winget isn't available, so $label can't be installed automatically."
    return $false
  }
  Info "Installing $label (you may be asked to accept its licence or allow changes)..."
  Quiet { winget install -e --id $id --source winget }
  Refresh-Path
  return $LASTEXITCODE -eq 0
}

Write-Host "==============================================================" -ForegroundColor Green
Write-Host "  NIFTY 50 OPTIONS PLATFORM - ONE TIME SETUP" -ForegroundColor Green
Write-Host "==============================================================" -ForegroundColor Green
if (-not (Test-Path $Bundle)) { throw "The bundle is missing: $Bundle (keep the 'files' folder next to Setup.bat)" }

# ---------------------------------------------------------------------------------------------
Step 1 'Where to install'
if (-not $InstallRoot) { $InstallRoot = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Algo' }
$InstallRoot = Ask-Text 'Install the platform in' $InstallRoot
$DataDir = Ask-Text 'Keep the databases in (must NOT be inside OneDrive)' $DataDir
if ($env:OneDrive -and $DataDir.StartsWith($env:OneDrive, [StringComparison]::OrdinalIgnoreCase)) {
  Warn 'That data folder is inside OneDrive, which can corrupt the databases while they are written.'
  if (-not (Ask-YesNo 'Use it anyway?' $false)) { $DataDir = 'C:\SPVH-Trading-Data'; Info "Using $DataDir" }
}
$Project = Join-Path $InstallRoot $AppName
Info "Code     -> $Project"
Info "Data     -> $DataDir"
if (-not (Ask-YesNo 'Continue?' $true)) { Write-Host 'Stopped. Nothing was changed.'; exit 1 }

# ---------------------------------------------------------------------------------------------
Step 2 'Required programs (Python, Node.js, Git, GitHub CLI)'
if ($SkipPrereqs) { Info 'Skipped (-SkipPrereqs).' } else {
  $py = Find-Python
  if ($py) { Good ("Python " + (& $py[0] @($py | Select-Object -Skip 1) --version)) }
  elseif (Ask-YesNo 'Python 3.13 is missing. Install it now?' $true) { [void](Winget-Install 'Python.Python.3.13' 'Python 3.13') }
  $nodeOk = $false
  if (Has 'node') { $nv = (node --version).TrimStart('v'); $nodeOk = [version]$nv -ge [version]'20.19.0' }
  if ($nodeOk) { Good "Node.js $(node --version)" }
  elseif (Ask-YesNo 'Node.js 20.19+ is missing. Install Node.js LTS now?' $true) { [void](Winget-Install 'OpenJS.NodeJS.LTS' 'Node.js LTS') }
  if (Has 'git') { Good (git --version) }
  elseif (Ask-YesNo 'Git is missing. Install it now?' $true) { [void](Winget-Install 'Git.Git' 'Git') }
  if (Has 'gh') { Good 'GitHub CLI' }
  elseif (Ask-YesNo 'GitHub CLI (for signing in to GitHub) is missing. Install it now?' $true) { [void](Winget-Install 'GitHub.cli' 'GitHub CLI') }
}
$py = Find-Python
if (-not $py) { throw 'Python 3.11+ is still not available. Install Python 3.13 from python.org, then run Setup.bat again.' }
if (-not (Has 'npm')) { throw 'Node.js is still not available. Install Node.js LTS from nodejs.org, then run Setup.bat again.' }

# ---------------------------------------------------------------------------------------------
Step 3 'Unpacking the bundle'
$tmp = Join-Path $env:TEMP "nifty-setup-$stamp"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
& "$env:SystemRoot\System32\tar.exe" -x -f $Bundle -C $tmp
if ($LASTEXITCODE -ne 0) { throw 'Unpacking failed: the bundle may be incomplete. Copy it again.' }
$manifest = Get-Content (Join-Path $tmp 'manifest.json') -Raw | ConvertFrom-Json
Info "Bundle made $($manifest.created) on $($manifest.source_pc), code at commit $($manifest.git_head)"
New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
if (Test-Path $Project) {
  Warn "$Project already exists."
  if (-not (Ask-YesNo 'Keep it as a renamed backup and install the bundled copy?' $true)) { throw 'Stopped: existing install left untouched.' }
  Move-Aside $Project
}
Move-Item (Join-Path $tmp "app\$AppName") $Project
Good "Code in $Project"

# ---------------------------------------------------------------------------------------------
Step 4 'Restoring the databases'
if ((Test-Path (Join-Path $DataDir 'trading.db')) -or (Test-Path (Join-Path $DataDir 'nifty_options.db'))) {
  Warn "$DataDir already has databases."
  if (Ask-YesNo 'Keep them as a renamed backup and restore the bundled ones?' $true) { Move-Aside $DataDir }
  else { Info 'Keeping the existing databases; the bundled ones are not used.' }
}
if (-not (Test-Path (Join-Path $DataDir 'trading.db'))) {
  New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
  Get-ChildItem (Join-Path $tmp 'data') | Move-Item -Destination $DataDir
  Good "Databases in $DataDir"
}

# ---------------------------------------------------------------------------------------------
Step 5 'Python environment and frontend packages (needs internet, a few minutes)'
Quiet { & $py[0] @($py | Select-Object -Skip 1) -m venv (Join-Path $Project '.venv') }
$VPy = Join-Path $Project '.venv\Scripts\python.exe'
if (-not (Test-Path $VPy)) { throw 'Creating the Python environment failed.' }
Quiet { & $VPy -m pip install --quiet --disable-pip-version-check --upgrade pip }
Quiet { & $VPy -m pip install --quiet --disable-pip-version-check -r (Join-Path $tmp 'requirements-lock.txt') }
if ($LASTEXITCODE -ne 0) { throw 'Installing the Python packages failed (check the internet connection, then run Setup.bat again).' }
Good 'Python packages installed (same versions as the old PC)'
Push-Location (Join-Path $Project 'frontend')
try {
  Quiet { npm ci --no-audit --no-fund --loglevel=error }
  if ($LASTEXITCODE -ne 0) { throw 'Installing the frontend packages failed (npm ci).' }
} finally { Pop-Location }
Good 'Frontend packages installed'
$Helper = Join-Path $Project 'setup\setup_helper.py'
$Cfg = Join-Path $Project 'config.json'
& $VPy $Helper set-config $Cfg data_dir $DataDir
Good "config.json points at $DataDir"

# ---------------------------------------------------------------------------------------------
Step 6 'Connections'
if ($SkipConnections) { Info 'Skipped (-SkipConnections).' } else {
  # Zerodha
  Write-Host ""; Write-Host "  -- Zerodha (Kite Connect)" -ForegroundColor White
  $key = (& $VPy $Helper get-config $Cfg api_key --mask)
  if ($key) { Info "Saved API key: $key" }
  if (-not $key -or -not (Ask-YesNo 'Keep the saved Zerodha API key and secret?' $true)) {
    $k = Read-Host '  Zerodha API key'
    $s = Read-Host '  Zerodha API secret' -AsSecureString
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
    & $VPy $Helper set-config $Cfg api_key $k.Trim()
    & $VPy $Helper set-config $Cfg api_secret $plain.Trim()
    $plain = $null
    Good 'Zerodha keys saved to config.json'
  }
  $redirect = (& $VPy $Helper get-config $Cfg redirect_url)
  Info "In the Kite developer console (developers.kite.trade) check:"
  Info "  - Redirect URL is: $redirect"
  Info "  - Static IP matches this laptop's internet connection (needed for LIVE orders only)"
  Info 'You log in to Zerodha every morning from the dashboard, as before.'

  # Cloudflare
  Write-Host ""; Write-Host "  -- Cloudflare team site and NIFTY collector" -ForegroundColor White
  $relay = (& $VPy $Helper get-config $Cfg desk_relay)
  $sec = (& $VPy $Helper get-config $Cfg desk_relay_secret --mask)
  if ($relay -and $sec) {
    Good "Linked to $($relay -replace '^wss://','https://' -replace '/relay$','') (secret saved)"
    Info 'Nothing else is needed: the backend connects by itself when it starts.'
  } else { Warn 'No Cloudflare link in config.json (desk_relay / desk_relay_secret); the team site will not get data.' }
  if (Ask-YesNo 'Sign in to Cloudflare too? (only needed to change and redeploy the team site)' $false) {
    Push-Location (Join-Path $Project 'frontend'); try { npx --yes wrangler@4 login } finally { Pop-Location }
  }

  # GitHub
  Write-Host ""; Write-Host "  -- GitHub (code backup)" -ForegroundColor White
  if (Has 'git') {
    $remote = Quiet { git -C $Project remote get-url origin 2>$null }
    Info "Code repository: $remote"
    if (Has 'gh') {
      $who = Quiet { gh auth status 2>&1 | Out-String } | Select-String 'account (\S+)' | Select-Object -First 1
      if ($who) { Info "Signed in to GitHub as: $($who.Matches[0].Groups[1].Value)" }
      if (Ask-YesNo 'Sign in to GitHub now with the account that owns the repository? (opens the browser)' (-not $who)) {
        Quiet { gh auth login --hostname github.com --git-protocol https --web }
        Quiet { gh auth setup-git }
      }
    }
    Quiet { git -C $Project fetch -q origin 2>$null }
    $ahead = Quiet { git -C $Project rev-list --count '@{u}..HEAD' 2>$null }
    if ($ahead -and [int]$ahead -gt 0) {
      Info "$ahead commit(s) made on the old PC are not on GitHub yet."
      if (Ask-YesNo 'Push them now?' $true) {
        Quiet { git -C $Project push origin HEAD }
        if ($LASTEXITCODE -eq 0) { Good 'Pushed' } else { Warn 'Push refused: sign in to GitHub with the account that owns the repository, then run: git push' }
      }
    } else { Good 'Code matches GitHub' }
  } else { Warn 'Git is not installed; skipped.' }
}

# ---------------------------------------------------------------------------------------------
Step 7 'Claude chat and memory'
$newData = $DataDir
& $VPy $Helper restore-claude (Join-Path $tmp 'claude') $Project $ClaudeHome --old $manifest.source_project --old-data $manifest.source_data_dir --new-data $newData
$claudeApp = (Has 'claude') -or (Test-Path (Join-Path $env:LOCALAPPDATA 'AnthropicClaude')) -or (Test-Path (Join-Path $env:LOCALAPPDATA 'Programs\Claude'))
if (-not $claudeApp) {
  Warn 'The Claude app is not installed yet.'
  if (Ask-YesNo 'Open the Claude download page?' $true) { Start-Process 'https://claude.ai/download' }
}
Info "To continue the old chat: open Claude Code in '$Project' and resume the session listed above."

# ---------------------------------------------------------------------------------------------
Step 8 'Desktop shortcut'
if ($SkipShortcut) { Info 'Skipped (-SkipShortcut).' } else {
  $lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Nifty Trading Platform.lnk'
  $ws = New-Object -ComObject WScript.Shell
  $sc = $ws.CreateShortcut($lnk)
  $sc.TargetPath = Join-Path $Project 'scripts\start-platform.bat'
  $sc.WorkingDirectory = $Project
  $sc.IconLocation = "$env:SystemRoot\System32\imageres.dll,144"
  $sc.Description = 'Start the Nifty 50 Options backend (8000) and frontend (3000)'
  $sc.Save()
  Good "Shortcut: $lnk"
}

# ---------------------------------------------------------------------------------------------
Step 9 'Health check'
Push-Location $Project
try {
  $env:PYTHONIOENCODING = 'utf-8'
  $out = Quiet { & $VPy -c "import sys, backend.main as m; print(len(m.app.routes)); print(sys.modules['backend.storage.engine'].DB_PATH); print(sys.modules['backend.storage.nifty_options_engine'].DB_PATH)" 2>&1 }
  if ($LASTEXITCODE -ne 0) { Warn 'The backend failed to load:'; $out | Select-Object -Last 5 | ForEach-Object { Info $_ } }
  else {
    $lines = @($out | Select-Object -Last 3)
    Good "Backend loads ($($lines[0]) routes)"
    Good "Trades DB : $($lines[1])"
    Good "NIFTY DB  : $($lines[2])"
  }
} finally { Pop-Location }
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "==============================================================" -ForegroundColor Green
Write-Host "  SETUP COMPLETE" -ForegroundColor Green
Write-Host "  Start the platform any time with the desktop shortcut" -ForegroundColor Green
Write-Host "  'Nifty Trading Platform', then log in to Zerodha on the dashboard." -ForegroundColor Green
Write-Host "==============================================================" -ForegroundColor Green
if (-not $NoStart -and (Ask-YesNo 'Start the platform now?' $false)) {
  Start-Process -FilePath (Join-Path $Project 'scripts\start-platform.bat') -WorkingDirectory $Project
}
