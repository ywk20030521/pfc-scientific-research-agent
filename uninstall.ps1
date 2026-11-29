param(
  [string]$TargetSkillsRoot = (Join-Path $HOME ".codex\skills"),
  [switch]$Force,
  [switch]$DryRun,
  [switch]$LegacySkillInstall
)

$ErrorActionPreference = "Stop"
$pluginName = "pfc-scientific-research-agent"
$marketplaceName = "pfc-local"
$pluginSelector = "$pluginName@$marketplaceName"

if ($LegacySkillInstall) {
  $target = Join-Path $TargetSkillsRoot "pfc-expert-plugin"
  $manifest = Join-Path $target "plugin.json"
  if (-not (Test-Path -LiteralPath $manifest)) {
    Write-Output "Legacy skill is not installed: $target"
    exit 0
  }
  $identity = (Get-Content -Raw -LiteralPath $manifest | ConvertFrom-Json).name
  if ($identity -ne $pluginName) {
    throw "Refusing to uninstall: target identity is not $pluginName."
  }
  if ($DryRun) {
    Write-Output "Dry run passed. Would remove: $target"
    exit 0
  }
  if (-not $Force) {
    throw "Refusing to remove without -Force: $target"
  }
  Remove-Item -LiteralPath $target -Recurse -Force
  Write-Output "Removed legacy skill: $target"
  exit 0
}

$codex = Get-Command codex -ErrorAction Stop
if ($DryRun) {
  Write-Output "Dry run passed. Would remove official plugin: $pluginSelector"
  exit 0
}
& $codex.Source plugin remove $pluginSelector --json
if ($LASTEXITCODE -ne 0) {
  throw "Official plugin removal failed: $pluginSelector"
}
