$ErrorActionPreference = "Stop"

$pluginRoot = Split-Path -Parent $PSScriptRoot
$gateway = Join-Path $PSScriptRoot "pfc_gateway.py"
$configuredPython = $env:PFC_PLUGIN_PYTHON
$runtimePathFile = Join-Path $pluginRoot "runtime\python-path.txt"

if ($configuredPython -and (Test-Path -LiteralPath $configuredPython)) {
  & $configuredPython $gateway
  exit $LASTEXITCODE
}

if (Test-Path -LiteralPath $runtimePathFile) {
  $runtimePython = (Get-Content -Raw -LiteralPath $runtimePathFile).Trim()
  if ($runtimePython -and (Test-Path -LiteralPath $runtimePython)) {
    & $runtimePython -c "import sys" 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
      & $runtimePython $gateway
      exit $LASTEXITCODE
    }
  }
}

$uv = Get-Command uv -ErrorAction SilentlyContinue
if ($uv) {
  & $uv.Source run --quiet --project $pluginRoot python $gateway
  exit $LASTEXITCODE
}

$python = Get-Command python -ErrorAction Stop
& $python.Source $gateway
exit $LASTEXITCODE
