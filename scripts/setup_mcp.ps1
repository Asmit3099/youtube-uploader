# Registers the youtube-uploader MCP server with the Claude desktop app.
# Run via scripts\setup_mcp.bat (double-click). Safe to run again.
#
# Optional, for testing:  -ConfigDir <dir>[,<dir>...]  use these folders instead of the Claude ones
#                         -ConfigOnly                 skip the pip install and server check
param([string[]]$ConfigDir, [switch]$ConfigOnly)

$ErrorActionPreference = 'Stop'
$kit = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)  # project root (this file is in scripts\)
$py  = Join-Path $kit '.venv\Scripts\python.exe'
$srv = Join-Path $kit 'mcp_server.py'
$name = 'youtube-uploader'

if (-not $ConfigOnly) {
  Write-Host "`n[1/3] Installing mcp into the project venv..." -ForegroundColor Cyan
  if (-not (Test-Path $py)) { throw "Venv Python not found: $py" }
  & $py -m pip install --quiet -r (Join-Path $kit "requirements.txt")
  if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

  Write-Host "[2/3] Checking the server loads..." -ForegroundColor Cyan
  & $py -c "import sys; sys.path.insert(0, r'$kit'); import mcp_server; print('  server OK')"
  if ($LASTEXITCODE -ne 0) { throw "mcp_server.py failed to load" }
}

Write-Host "[3/3] Adding it to the Claude desktop config..." -ForegroundColor Cyan
if ($ConfigDir) {
  $dirs = @($ConfigDir -split ',' | Where-Object { $_.Trim() })  # "-File" passes a list as one string
} else {
  $dirs = @(Join-Path $env:APPDATA 'Claude')
  # Microsoft Store install keeps its config in a virtualized folder. Inside a packaged
  # process this can be the SAME file as the one above, so every step below allows for that.
  Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Packages') -Directory -Filter 'Claude_*' -ErrorAction SilentlyContinue |
    ForEach-Object { $p = Join-Path $_.FullName 'LocalCache\Roaming\Claude'; if (Test-Path $p) { $dirs += $p } }
  # Newer app versions keep the config they actually read in %LOCALAPPDATA%\Claude-Data\<install id>
  Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Claude-Data') -Directory -ErrorAction SilentlyContinue |
    Where-Object { Test-Path (Join-Path $_.FullName 'claude_desktop_config.json') } |
    ForEach-Object { $dirs += $_.FullName }
  if (Get-Process -Name 'Claude' -ErrorAction SilentlyContinue) {
    Write-Host "  WARNING: Claude is running and may overwrite this change when it quits." -ForegroundColor Yellow
    Write-Host "  For a reliable result: quit Claude from the tray icon, then run this again." -ForegroundColor Yellow
  }
}
$seen = @{}
$dirs = @($dirs | ForEach-Object { [IO.Path]::GetFullPath($_).TrimEnd('\') } |
          Where-Object { -not $seen.ContainsKey($_.ToLower()) -and ($seen[$_.ToLower()] = $true) })

$utf8 = New-Object System.Text.UTF8Encoding $false
$entry = [pscustomobject]@{ command = $py; args = @($srv) }

function Read-Config([string]$file) {
  if (-not (Test-Path $file)) { return [pscustomobject]@{} }
  $raw = [IO.File]::ReadAllText($file)
  if (-not $raw.Trim()) { return [pscustomobject]@{} }
  try { $cfg = $raw | ConvertFrom-Json } catch { throw "Not valid JSON, left unchanged: $file`n$($_.Exception.Message)" }
  if ($cfg -isnot [pscustomobject]) { throw "Expected a JSON object, left unchanged: $file" }
  return $cfg
}

function Get-ServerNames($cfg) {
  if ($cfg.PSObject.Properties['mcpServers'] -and $cfg.mcpServers) { return @($cfg.mcpServers.PSObject.Properties | ForEach-Object Name) }
  return @()
}

function Write-Config([string]$file, $cfg) {
  # Write to a temp file and swap it in, so nothing ever reads a half-written config.
  $tmp = "$file.tmp-$PID"
  [IO.File]::WriteAllText($tmp, ($cfg | ConvertTo-Json -Depth 50), $utf8)
  if (Test-Path $file) {
    try { [IO.File]::Replace($tmp, $file, $null) }
    catch { Copy-Item $tmp $file -Force; Remove-Item $tmp -Force }
  } else {
    Move-Item $tmp $file
  }
}

function Merge-Config([string]$file, $original) {
  # Start from what is in the file NOW (it may be an alias of a file written a moment ago),
  # put back any server the original had that went missing, then set our entry.
  $cfg = Read-Config $file
  if (-not ($cfg.PSObject.Properties['mcpServers'] -and $cfg.mcpServers)) {
    if ($cfg.PSObject.Properties['mcpServers']) { $cfg.mcpServers = [pscustomobject]@{} }
    else { $cfg | Add-Member -NotePropertyName mcpServers -NotePropertyValue ([pscustomobject]@{}) }
  }
  foreach ($p in $original.PSObject.Properties) {
    if ($p.Name -ne 'mcpServers' -and -not $cfg.PSObject.Properties[$p.Name]) {
      $cfg | Add-Member -NotePropertyName $p.Name -NotePropertyValue $p.Value
    }
  }
  if ($original.PSObject.Properties['mcpServers'] -and $original.mcpServers) {
    foreach ($s in $original.mcpServers.PSObject.Properties) {
      if (-not $cfg.mcpServers.PSObject.Properties[$s.Name]) {
        $cfg.mcpServers | Add-Member -NotePropertyName $s.Name -NotePropertyValue $s.Value
      }
    }
  }
  if ($cfg.mcpServers.PSObject.Properties[$name]) { $cfg.mcpServers.$name = $entry }
  else { $cfg.mcpServers | Add-Member -NotePropertyName $name -NotePropertyValue $entry }
  Write-Config $file $cfg
}

function Test-Config([string]$file, $original) {
  # Returns a list of problems; empty means the file is good.
  try { $cfg = Read-Config $file } catch { return @("$_") }
  $now = Get-ServerNames $cfg
  $problems = @()
  foreach ($n in (Get-ServerNames $original)) { if ($now -notcontains $n) { $problems += "lost server '$n'" } }
  foreach ($p in $original.PSObject.Properties) { if (-not $cfg.PSObject.Properties[$p.Name]) { $problems += "lost setting '$($p.Name)'" } }
  $e = if ($now -contains $name) { $cfg.mcpServers.$name } else { $null }
  if (-not $e -or $e.command -ne $py -or (@($e.args) -join '|') -ne $srv) { $problems += "'$name' entry missing or wrong" }
  return $problems
}

# 1) Read and check every config BEFORE writing any, so a bad file stops the run with nothing changed.
$files = [ordered]@{}
foreach ($dir in $dirs) {
  $file = Join-Path $dir 'claude_desktop_config.json'
  $files[$file] = Read-Config $file
}

# 2) Back up and update each one.
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
foreach ($file in $files.Keys) {
  $dir = Split-Path -Parent $file
  if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
  if (Test-Path $file) {
    $bak = "$file.bak-$stamp"
    if (-not (Test-Path $bak)) { Copy-Item $file $bak }  # same file seen twice: keep the first (original) copy
  }
  Merge-Config $file $files[$file]
}

# 3) Re-read every file and confirm nothing was lost; repair once if something was.
foreach ($file in $files.Keys) {
  $problems = Test-Config $file $files[$file]
  if ($problems) {
    Write-Host "  repairing $file ($($problems -join '; '))" -ForegroundColor Yellow
    Merge-Config $file $files[$file]
    $problems = Test-Config $file $files[$file]
    if ($problems) { throw "Could not update $file safely: $($problems -join '; '). Backup: $file.bak-$stamp" }
  }
  $servers = Get-ServerNames (Read-Config $file)
  Write-Host "  updated: $file  (servers: $($servers -join ', '))" -ForegroundColor Green
}

Write-Host "`nDone. Now FULLY quit Claude (system tray icon > Quit) and open it again." -ForegroundColor Yellow
