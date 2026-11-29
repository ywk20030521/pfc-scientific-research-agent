param(
  [string]$TargetSkillsRoot = (Join-Path $HOME ".codex\skills"),
  [switch]$Force,
  [switch]$LegacySkillInstall
)

$ErrorActionPreference = "Stop"
$pluginRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$buildRoot = Join-Path $pluginRoot "dist\pfc-expert-plugin"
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

& $pythonPath (Join-Path $pluginRoot "scripts\build_package.py") --output $buildRoot | Out-Null
if ($LASTEXITCODE -ne 0) {
  throw "Package build failed."
}

if ($LegacySkillInstall) {
  $target = Join-Path $TargetSkillsRoot "pfc-expert-plugin"
  if (Test-Path -LiteralPath $target) {
    $existingManifest = Join-Path $target "plugin.json"
    $identity = $null
    if (Test-Path -LiteralPath $existingManifest) {
      $identity = (Get-Content -Raw -LiteralPath $existingManifest | ConvertFrom-Json).name
    }
    if ($identity -ne $pluginName) {
      throw "Refusing to replace a target that is not $pluginName`: $target"
    }
    if (-not $Force) {
      throw "Target already exists: $target. Re-run with -Force to replace the verified plugin."
    }
  }
  New-Item -ItemType Directory -Path $TargetSkillsRoot -Force | Out-Null
  if (Test-Path -LiteralPath $target) {
    Remove-Item -LiteralPath $target -Recurse -Force
  }
  Copy-Item -LiteralPath $buildRoot -Destination $target -Recurse
  $env:PFC_PLUGIN_INSTALL_TARGET = $target
  $status = & $pythonPath (Join-Path $target "scripts\plugin_status.py") doctor
  Remove-Item Env:\PFC_PLUGIN_INSTALL_TARGET -ErrorAction SilentlyContinue
  $status | Write-Output
  if ($LASTEXITCODE -ne 0) {
    throw "Legacy skill installation failed its doctor check."
  }
  Write-Output "Legacy skill installed to: $target"
  exit 0
}

$codex = Get-Command codex -ErrorAction Stop
$marketplaces = & $codex.Source plugin marketplace list --json | ConvertFrom-Json
$knownMarketplace = @($marketplaces.marketplaces) | Where-Object { $_.name -eq $marketplaceName }
if (-not $knownMarketplace) {
  & $codex.Source plugin marketplace add $pluginRoot --json | Out-Null
  if ($LASTEXITCODE -ne 0) {
    throw "Failed to add local marketplace: $pluginRoot"
  }
}

$installed = & $codex.Source plugin add $pluginSelector --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) {
  throw "Official plugin installation failed: $pluginSelector"
}

$env:PFC_PLUGIN_PYTHON = $pythonPath
$doctor = & $pythonPath (Join-Path $installed.installedPath "scripts\plugin_status.py") doctor
Remove-Item Env:\PFC_PLUGIN_PYTHON -ErrorAction SilentlyContinue
$doctor | Write-Output
if ($LASTEXITCODE -ne 0) {
  throw "Installed official plugin failed its doctor check."
}

$buildManifest = Get-Content -Raw -LiteralPath (Join-Path $buildRoot "build_manifest.json") | ConvertFrom-Json
$installReport = [ordered]@{
  status = "PASS"
  install_mode = "official_agent_plugin"
  plugin_id = $installed.pluginId
  installed_utc = [DateTime]::UtcNow.ToString("o")
  marketplace = $marketplaceName
  source = $buildRoot
  installed_path = $installed.installedPath
  package_sha256 = $buildManifest.sha256
  capability_count = $buildManifest.capability_count
}
$reportPath = Join-Path $pluginRoot "acceptance\official_install_report.json"
$reportJson = $installReport | ConvertTo-Json -Depth 6
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($reportPath, $reportJson, $utf8NoBom)

Write-Output "Installed official plugin: $pluginSelector"
Write-Output "Installed path: $($installed.installedPath)"
Write-Output "Install report: $reportPath"
