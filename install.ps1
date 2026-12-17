param(
  [Alias("Host")]
  [Parameter(Mandatory=$true)]
  [ValidateSet("codex","claude","cursor","gemini","zcode","workbuddy","opencode","kimi","trae","deepseek-harness")]
  [string]$TargetHost,
  [string]$ProjectDir = (Get-Location).Path,
  [string]$WorkbuddyConfigDir = (Join-Path $HOME ".workbuddy"),
  [string]$TargetSkillsRoot = (Join-Path $HOME ".codex\skills"),
  [switch]$Force,
  [switch]$LegacySkillInstall,
  [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$pluginRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$buildRoot = Join-Path $pluginRoot "dist\pfc-expert-plugin"
$stageRoot = Join-Path $pluginRoot ("dist\host-" + $TargetHost)
$marketplaceName = "pfc-local"
$pluginName = "pfc-scientific-research-agent"
$pluginSelector = "$pluginName@$marketplaceName"
$hookLayoutRoot = ""
$hookHost = ""

function Get-Sha256 {
  param([string]$Path)
  $sha = [System.Security.Cryptography.SHA256]::Create()
  try {
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    return ([System.BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant()
  } finally {
    $sha.Dispose()
  }
}

function Test-SameItem {
  param([string]$Source, [string]$Destination)
  if ((Test-Path -LiteralPath $Source -PathType Leaf) -and
      (Test-Path -LiteralPath $Destination -PathType Leaf)) {
    return ((Get-Sha256 -Path $Source) -eq (Get-Sha256 -Path $Destination))
  }
  if (-not ((Test-Path -LiteralPath $Source -PathType Container) -and
            (Test-Path -LiteralPath $Destination -PathType Container))) {
    return $false
  }
  $sourceFiles = @(Get-ChildItem -LiteralPath $Source -Recurse -File)
  $destinationFiles = @(Get-ChildItem -LiteralPath $Destination -Recurse -File)
  if ($sourceFiles.Count -ne $destinationFiles.Count) { return $false }
  foreach ($file in $sourceFiles) {
    $relative = $file.FullName.Substring($Source.Length).TrimStart('\','/')
    $target = Join-Path $Destination $relative
    if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { return $false }
    if ((Get-Sha256 -Path $file.FullName) -ne
        (Get-Sha256 -Path $target)) { return $false }
  }
  return $true
}

function Copy-SafeItem {
  param(
    [string]$Source,
    [string]$Destination,
    [switch]$Recurse
  )
  if (Test-Path -LiteralPath $Destination) {
    if (Test-SameItem -Source $Source -Destination $Destination) { return }
    if (-not $Force) {
      throw "BLOCKED: target differs; use -Force: $Destination"
    }
    Remove-Item -LiteralPath $Destination -Recurse -Force
  }
  $parent = Split-Path -Parent $Destination
  if ($parent) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
  if ($Recurse) {
    Copy-Item -LiteralPath $Source -Destination $Destination -Recurse -Force
  } else {
    Copy-Item -LiteralPath $Source -Destination $Destination -Force
  }
}

function Get-ComparablePath {
  param([string]$Path)
  $full = [System.IO.Path]::GetFullPath($Path).TrimEnd('\','/')
  if ($full.StartsWith('\\?\')) { $full = $full.Substring(4) }
  return $full.ToLowerInvariant()
}

$configuredPython = $env:PFC_PLUGIN_PYTHON
if ($configuredPython -and (Test-Path -LiteralPath $configuredPython)) {
  $pythonPath = $configuredPython
} else {
  $python = Get-Command python -ErrorAction Stop
  $pythonPath = $python.Source
}

if (-not $SkipBuild) {
  Write-Output "[1/4] Building plugin package ..."
  & $pythonPath (Join-Path $pluginRoot "scripts\build_package.py") --output $buildRoot | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "Package build failed." }
}

if ($LegacySkillInstall) {
  $legacyTarget = Join-Path $TargetSkillsRoot "pfc-expert-plugin"
  Copy-SafeItem -Source $buildRoot -Destination $legacyTarget -Recurse
  $legacyManifest = Join-Path $legacyTarget "plugin.json"
  if (-not (Test-Path -LiteralPath $legacyManifest -PathType Leaf)) {
    throw "Legacy skill install is missing plugin.json: $legacyTarget"
  }
  $legacyIdentity = (Get-Content -Raw -LiteralPath $legacyManifest | ConvertFrom-Json).name
  if ($legacyIdentity -ne $pluginName) {
    throw "Legacy skill identity mismatch: $legacyIdentity"
  }
  Write-Output "Installed legacy standalone skill: $legacyTarget"
  exit 0
}

Write-Output "[2/4] Materializing host-official layout for: $TargetHost ..."
$officialArgs = @(
  "--host", $TargetHost,
  "--source", $buildRoot,
  "--output", $stageRoot,
  "--plugin-root", ($pluginRoot -replace '\\','/')
)
& $pythonPath (Join-Path $pluginRoot "scripts\host_official_install.py") @officialArgs
if ($LASTEXITCODE -ne 0) { throw "Host-official layout failed." }

Write-Output "[3/4] Installing to host-official location ..."
switch ($TargetHost) {
  "codex" {
    $codexCmd = Get-Command codex -ErrorAction Stop
    $marketplaces = & $codexCmd.Source plugin marketplace list --json | ConvertFrom-Json
    $known = @($marketplaces.marketplaces) | Where-Object { $_.name -eq $marketplaceName }
    $expectedRoot = Get-ComparablePath $pluginRoot
    $knownRoot = if ($known) { Get-ComparablePath $known.root } else { "" }
    if ($known -and $knownRoot -ne $expectedRoot) {
      & $codexCmd.Source plugin marketplace remove $marketplaceName --json | Out-Null
      if ($LASTEXITCODE -ne 0) {
        throw "Failed to replace stale marketplace: $($known.root)"
      }
      $known = $null
    }
    if (-not $known) {
      & $codexCmd.Source plugin marketplace add $pluginRoot --json | Out-Null
      if ($LASTEXITCODE -ne 0) { throw "Failed to add local marketplace: $pluginRoot" }
    }
    & $codexCmd.Source plugin add $pluginSelector --json | ConvertFrom-Json | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Official plugin installation failed: $pluginSelector" }
    Write-Output "  Installed via Codex plugin manager: $pluginSelector"
    $codexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME ".codex" }
    $finalizeJson = & $pythonPath (Join-Path $pluginRoot "scripts\finalize_host_hooks.py") `
      --host codex --config-root $codexHome
    if ($LASTEXITCODE -ne 0) { throw "Codex hook finalization failed." }
    $finalize = $finalizeJson | ConvertFrom-Json
    Write-Output "  Verified hook binding -> $($finalize.layout_root)"
    $hookLayoutRoot = $finalize.layout_root
    $hookHost = "codex"
  }
  "claude" {
    $claudeCmd = Get-Command claude -ErrorAction Stop
    & $claudeCmd.Source plugin marketplace add $pluginRoot | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Failed to add Claude marketplace." }
    & $claudeCmd.Source plugin install $pluginName | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Failed to install Claude plugin." }
    Write-Output "  Installed via Claude plugin manager: $pluginName"
    $claudeHome = if ($env:CLAUDE_CONFIG_DIR) {
      $env:CLAUDE_CONFIG_DIR
    } else {
      Join-Path $HOME ".claude"
    }
    $finalizeJson = & $pythonPath (Join-Path $pluginRoot "scripts\finalize_host_hooks.py") `
      --host claude --config-root $claudeHome
    if ($LASTEXITCODE -ne 0) { throw "Claude hook finalization failed." }
    $finalize = $finalizeJson | ConvertFrom-Json
    Write-Output "  Verified hook binding -> $($finalize.layout_root)"
    $hookLayoutRoot = $finalize.layout_root
    $hookHost = "claude"
  }
  "opencode" {
    $opencodeRoot = Join-Path $ProjectDir ".opencode"
    New-Item -ItemType Directory -Path $opencodeRoot -Force | Out-Null
    Copy-SafeItem -Source (Join-Path $stageRoot ".opencode\pfc") `
      -Destination (Join-Path $opencodeRoot "pfc") -Recurse
    Copy-SafeItem -Source (Join-Path $stageRoot ".opencode\plugins\pfc-opencode") `
      -Destination (Join-Path $opencodeRoot "plugins\pfc-opencode") -Recurse
    Write-Output "  runtime -> $opencodeRoot\pfc; plugin -> $opencodeRoot\plugins\pfc-opencode"
    & $pythonPath (Join-Path $pluginRoot "scripts\materialize_opencode.py") `
      --layout-root $opencodeRoot --python $pythonPath | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "OpenCode binding failed." }
    $hookLayoutRoot = Join-Path $opencodeRoot "pfc"
    $hookHost = "opencode"
  }
  { $_ -in @("cursor","gemini","kimi","trae","deepseek-harness") } {
    switch ($TargetHost) {
      "cursor" {
        $target = Join-Path $ProjectDir ".cursor"
        New-Item -ItemType Directory -Path $target -Force | Out-Null
        Copy-SafeItem -Source (Join-Path $stageRoot ".cursor\hooks.json") -Destination (Join-Path $target "hooks.json")
        Copy-SafeItem -Source (Join-Path $stageRoot ".cursor\hooks") -Destination (Join-Path $target "hooks") -Recurse
        Write-Output "  hooks -> $target\hooks.json (+ self-contained hooks\)"
        & $pythonPath (Join-Path $pluginRoot "hooks\materialize_hooks.py") `
          --host cursor --layout-root $target | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Cursor hook materialization failed." }
        & $pythonPath (Join-Path $pluginRoot "hooks\hook_preflight.py") `
          --host cursor --layout-root $target | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Cursor hook preflight failed." }
        $hookLayoutRoot = $target
        $hookHost = "cursor"
      }
      "gemini" {
        $target = Join-Path $ProjectDir ".gemini"
        New-Item -ItemType Directory -Path $target -Force | Out-Null
        Copy-SafeItem -Source (Join-Path $stageRoot ".gemini\settings.json") -Destination (Join-Path $target "settings.json")
        Copy-SafeItem -Source (Join-Path $stageRoot ".gemini\hooks") -Destination (Join-Path $target "hooks") -Recurse
        Write-Output "  hooks -> $target\settings.json (+ self-contained hooks\)"
        & $pythonPath (Join-Path $pluginRoot "hooks\materialize_hooks.py") `
          --host gemini --layout-root $target | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Gemini hook materialization failed." }
        & $pythonPath (Join-Path $pluginRoot "hooks\hook_preflight.py") `
          --host gemini --layout-root $target | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Gemini hook preflight failed." }
        $hookLayoutRoot = $target
        $hookHost = "gemini"
      }
      default {
        Copy-SafeItem -Source (Join-Path $stageRoot "AGENTS.md") -Destination (Join-Path $ProjectDir "AGENTS.md")
        Write-Output "  rules -> $ProjectDir\AGENTS.md"
      }
    }
    $assetRoot = Join-Path $ProjectDir ".pfc-scientific-research-agent"
    foreach ($d in @("skills","workflow","policies","knowledge","context","agents","assets","profile","tools","scripts")) {
      $src = Join-Path $stageRoot $d
      if (Test-Path -LiteralPath $src) {
        Copy-SafeItem -Source $src -Destination (Join-Path $assetRoot $d) -Recurse
      }
    }
    Write-Output "  plugin assets -> $assetRoot"
  }
  "workbuddy" {
    $workbuddyArgs = @(
      "--source", $stageRoot,
      "--config-dir", $WorkbuddyConfigDir
    )
    if ($Force) { $workbuddyArgs += "--force" }
    & $pythonPath (Join-Path $pluginRoot "scripts\install_workbuddy.py") @workbuddyArgs
    if ($LASTEXITCODE -ne 0) { throw "WorkBuddy installation failed." }
    $finalizeJson = & $pythonPath (Join-Path $pluginRoot "scripts\finalize_host_hooks.py") `
      --host workbuddy --config-root $WorkbuddyConfigDir
    if ($LASTEXITCODE -ne 0) { throw "WorkBuddy hook finalization failed." }
    $finalize = $finalizeJson | ConvertFrom-Json
    Write-Output "  Verified hook binding -> $($finalize.layout_root)"
    $hookLayoutRoot = $finalize.layout_root
    $hookHost = "workbuddy"
  }
  "zcode" {
    Write-Output "  Host-managed install tree ready at: $stageRoot"
    Write-Output "  Point your host at this directory or copy it into its plugin root."
  }
}

Write-Output "[4/4] Doctor check ..."
$env:PFC_PLUGIN_PYTHON = $pythonPath
if ($hookLayoutRoot) {
  $env:PFC_HOOK_LAYOUT_ROOT = $hookLayoutRoot
  $env:PFC_HOOK_HOST = $hookHost
}
$doctorScript = Join-Path $pluginRoot "scripts\plugin_status.py"
if ($hookLayoutRoot -and
    (Test-Path -LiteralPath (Join-Path $hookLayoutRoot "scripts\plugin_status.py"))) {
  $doctorScript = Join-Path $hookLayoutRoot "scripts\plugin_status.py"
  $installedPython = Join-Path $hookLayoutRoot ".venv\Scripts\python.exe"
  if (Test-Path -LiteralPath $installedPython) {
    $pythonPath = $installedPython
    $env:PFC_PLUGIN_PYTHON = $pythonPath
  }
}
$doctorExit = 1
for ($attempt = 1; $attempt -le 10; $attempt++) {
  $status = & $pythonPath $doctorScript doctor
  $doctorExit = $LASTEXITCODE
  if ($doctorExit -eq 0) { break }
  if ($attempt -lt 10) { Start-Sleep -Seconds 1 }
}
Remove-Item Env:\PFC_PLUGIN_PYTHON -ErrorAction SilentlyContinue
Remove-Item Env:\PFC_HOOK_LAYOUT_ROOT -ErrorAction SilentlyContinue
Remove-Item Env:\PFC_HOOK_HOST -ErrorAction SilentlyContinue
if ($doctorExit -ne 0) {
  $status | Select-Object -First 20 | Write-Output
  throw "Doctor failed; installation is not verified."
}
$status | Select-Object -First 20 | Write-Output

Write-Output "Installed ($TargetHost). Start a new agent session so the host loads the hooks."
Write-Output "Note: Codex/Claude plugin hooks may require /hooks review+trust on first use."
