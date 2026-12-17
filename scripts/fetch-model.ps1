#requires -Version 5.1
<#
.SYNOPSIS
Download and verify the pinned LaMa ONNX weights.
.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts\fetch-model.ps1
powershell -ExecutionPolicy Bypass -File scripts\fetch-model.ps1 --workers 8
#>
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$root = Split-Path -Parent $PSScriptRoot
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPy)) {
  Write-Host "ERROR: 找不到 .venv。请先运行 scripts\setup.ps1（或直接使用有 requests 的 Python 运行 scripts\fetch_model.py）。" -ForegroundColor Red
  exit 2
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
& $venvPy (Join-Path $root "scripts\fetch_model.py") @args
exit $LASTEXITCODE
