param(
  [Parameter(Mandatory=$true)]
  [ValidateSet("codex","claude","cursor","gemini","zcode","workbuddy","kimi","trae","deepseek-harness")]
  [string]$Host,
  [string]$ProjectDir = (Get-Location).Path,
  [string]$TargetSkillsRoot = (Join-Path $HOME ".codex\skills"),
  [switch]$Force,
  [switch]$LegacySkillInstall,
  [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$pluginRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$buildRoot = Join-Path $pluginRoot "dist\pfc-expert-plugin"
$stageRoot = Join-Path $pluginRoot ("dist\host-" + $Host)
$marketplaceName = "pfc-local"
$pluginName = "pfc-scientific-research-agent"
$pluginSelector = "$pluginName@$marketplaceName"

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

Write-Output "[2/4] Materializing host-official layout for: $Host ..."
$officialArgs = @(
  "--host", $Host,
  "--source", $buildRoot,
  "--output", $stageRoot,
  "--plugin-root", ($pluginRoot -replace '\\','/')
)
& $pythonPath (Join-Path $pluginRoot "scripts\host_official_install.py") @officialArgs
if ($LASTEXITCODE -ne 0) { throw "Host-official layout failed." }

Write-Output "[3/4] Installing to host-official location ..."
switch ($Host) {
  "codex" {
    $codexCmd = Get-Command codex -ErrorAction Stop
    $marketplaces = & $codexCmd.Source plugin marketplace list --json | ConvertFrom-Json
    $known = @($marketplaces.marketplaces) | Where-Object { $_.name -eq $marketplaceName }
    if (-not $known) {
      & $codexCmd.Source plugin marketplace add $pluginRoot --json | Out-Null
      if ($LASTEXITCODE -ne 0) { throw "Failed to add local marketplace: $pluginRoot" }
    }
    & $codexCmd.Source plugin add $pluginSelector --json | ConvertFrom-Json | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Official plugin installation failed: $pluginSelector" }
    Write-Output "  Installed via Codex plugin manager: $pluginSelector"
  }
  "claude" {
    $claudeCmd = Get-Command claude -ErrorAction Stop
    & $claudeCmd.Source plugin marketplace add $pluginRoot | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Failed to add Claude marketplace." }
    & $claudeCmd.Source plugin install $pluginName | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Failed to install Claude plugin." }
    Write-Output "  Installed via Claude plugin manager: $pluginName"
  }
  { $_ -in @("cursor","gemini","kimi","trae","deepseek-harness") } {
    switch ($Host) {
      "cursor" {
        $target = Join-Path $ProjectDir ".cursor"
        New-Item -ItemType Directory -Path $target -Force | Out-Null
        Copy-Item -LiteralPath (Join-Path $stageRoot ".cursor\hooks.json") -Destination (Join-Path $target "hooks.json") -Force
        Copy-Item -LiteralPath (Join-Path $stageRoot ".cursor\hooks") -Destination (Join-Path $target "hooks") -Recurse -Force
        Write-Output "  hooks -> $target\hooks.json (+ self-contained hooks\)"
      }
      "gemini" {
        $target = Join-Path $ProjectDir ".gemini"
        New-Item -ItemType Directory -Path $target -Force | Out-Null
        Copy-Item -LiteralPath (Join-Path $stageRoot ".gemini\settings.json") -Destination (Join-Path $target "settings.json") -Force
        Copy-Item -LiteralPath (Join-Path $stageRoot ".gemini\hooks") -Destination (Join-Path $target "hooks") -Recurse -Force
        Write-Output "  hooks -> $target\settings.json (+ self-contained hooks\)"
      }
      default {
        Copy-Item -LiteralPath (Join-Path $stageRoot "AGENTS.md") -Destination (Join-Path $ProjectDir "AGENTS.md") -Force
        Write-Output "  rules -> $ProjectDir\AGENTS.md"
      }
    }
    $assetRoot = Join-Path $ProjectDir ".pfc-scientific-research-agent"
    foreach ($d in @("skills","workflow","policies","knowledge","context","agents","assets","profile","tools","scripts")) {
      $src = Join-Path $stageRoot $d
      if (Test-Path -LiteralPath $src) {
        New-Item -ItemType Directory -Path (Join-Path $assetRoot $d) -Force | Out-Null
        Copy-Item -LiteralPath $src -Destination (Join-Path $assetRoot $d) -Recurse -Force
      }
    }
    Write-Output "  plugin assets -> $assetRoot"
  }
  { $_ -in @("workbuddy","zcode") } {
    Write-Output "  Host-managed install tree ready at: $stageRoot"
    Write-Output "  Point your host at this directory or copy it into its plugin root."
  }
}

Write-Output "[4/4] Doctor check ..."
$env:PFC_PLUGIN_PYTHON = $pythonPath
$status = & $pythonPath (Join-Path $pluginRoot "scripts\plugin_status.py") doctor
Remove-Item Env:\PFC_PLUGIN_PYTHON -ErrorAction SilentlyContinue
$status | Select-Object -First 20 | Write-Output

Write-Output "Installed ($Host). Start a new agent session so the host loads the hooks."
Write-Output "Note: Codex/Claude plugin hooks may require /hooks review+trust on first use."
