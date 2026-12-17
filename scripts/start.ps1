#requires -Version 5.1
<#
.SYNOPSIS
Start the Watermark AI local backend in the foreground.
Run setup.ps1 first. Stop the server with Ctrl+C.
#>
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$root = Split-Path -Parent $PSScriptRoot
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPy)) {
  Write-Host "ERROR: 尚未创建 .venv。请先在项目根目录运行：" -ForegroundColor Red
  Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1"
  exit 2
}
$model = Join-Path $root "backend\models\lama_fp32.onnx"
if (-not (Test-Path -LiteralPath $model)) {
  Write-Host "提示：尚未找到 LaMa 权重 $model" -ForegroundColor Yellow
  Write-Host "      可运行 powershell -ExecutionPolicy Bypass -File scripts\fetch-model.ps1 下载。" -ForegroundColor Yellow
  Write-Host "      后端仍会启动；/api/health 和扩展页面会给出同样的可操作提示。" -ForegroundColor Yellow
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONNOUSERSITE = "1"
Push-Location (Join-Path $root "backend")
try {
  & $venvPy (Join-Path $root "backend\run_server.py")
  exit $LASTEXITCODE
} finally {
  Pop-Location
}
