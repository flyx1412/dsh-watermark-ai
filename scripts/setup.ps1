#requires -Version 5.1
<#
.SYNOPSIS
Create the project .venv, install backend dependencies and fetch the LaMa weights.
.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -SkipModel
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Gpu
#>
[CmdletBinding()]
param(
  [string]$Python = "",
  [string]$PipIndex = "",
  [switch]$SkipModel,
  [switch]$Gpu
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$root = Split-Path -Parent $PSScriptRoot
$venvDir = Join-Path $root ".venv"
$venvPy = Join-Path $venvDir "Scripts\python.exe"

function Test-Python([string]$exe, [string[]]$prefix = @()) {
  try {
    $out = & $exe @prefix -c "import sys; print(sys.version_info[0], sys.version_info[1])" 2>$null
    if ($LASTEXITCODE -ne 0) { return $false }
    $parts = ($out -join " ").Trim().Split(" ")
    if ($parts.Count -lt 2) { return $false }
    $major = [int]$parts[0]; $minor = [int]$parts[1]
    return ($major -gt 3 -or ($major -eq 3 -and $minor -ge 10))
  } catch { return $false }
}

if ($Python -and (Test-Path -LiteralPath $Python)) {
  $pythonExe = (Resolve-Path -LiteralPath $Python).Path; $pythonArgs = @()
} else {
  $pythonExe = $null; $pythonArgs = @()
  $cmd = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd -and (Test-Python $cmd.Source)) { $pythonExe = $cmd.Source; $pythonArgs = @() }
  if (-not $pythonExe) {
    $py = Get-Command py -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($py -and (Test-Python $py.Source @("-3"))) { $pythonExe = $py.Source; $pythonArgs = @("-3") }
  }
  if (-not $pythonExe -and $env:DSH_HOME) {
    $bundled = Join-Path $env:DSH_HOME "dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
    if ((Test-Path -LiteralPath $bundled) -and (Test-Python $bundled)) { $pythonExe = $bundled; $pythonArgs = @() }
  }
  if (-not $pythonExe) {
    foreach ($candidate in @(
      "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
      "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
      "$env:ProgramFiles\Python312\python.exe",
      "C:\Python312\python.exe"
    )) {
      if ((Test-Path -LiteralPath $candidate) -and (Test-Python $candidate)) { $pythonExe = $candidate; $pythonArgs = @(); break }
    }
  }
}

if (-not $pythonExe) {
  Write-Host "ERROR: 没有找到 Python 3.10+。" -ForegroundColor Red
  Write-Host "请安装 Python 3.12（https://www.python.org/downloads/，勾选 Add python.exe to PATH），或运行："
  Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Python C:\Path\to\python.exe"
  exit 2
}

Write-Host "使用 Python: $pythonExe $($pythonArgs -join ' ')" -ForegroundColor Cyan
if (-not (Test-Path -LiteralPath $venvPy)) {
  Write-Host "创建虚拟环境 .venv ..."
  & $pythonExe @pythonArgs -m venv $venvDir
  if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPy)) { Write-Host "ERROR: 创建 .venv 失败。"; exit 3 }
}

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONNOUSERSITE = "1"
$indexes = if ($PipIndex) { @($PipIndex) } else {
  @("https://mirrors.aliyun.com/pypi/simple", "https://mirrors.cloud.tencent.com/pypi/simple", "https://repo.huaweicloud.com/repository/pypi/simple", "https://pypi.org/simple")
}
$reqFile = if ($Gpu) { "backend\requirements-gpu.txt" } else { "backend\requirements-cpu.txt" }
$runtimeLabel = if ($Gpu) { 'NVIDIA GPU (CUDA 13 / onnxruntime-gpu)' } else { 'CPU (onnxruntime)' }
Write-Host "推理运行时：$runtimeLabel" -ForegroundColor Cyan

# Phase 1: common dependencies.  RapidOCR declares a dependency on the CPU
# `onnxruntime` distribution, so pip may pull it in implicitly here.  It is
# removed in phase 2 and never allowed to overwrite the GPU runtime files.
$commonInstalled = $false
foreach ($idx in $indexes) {
  Write-Host "安装通用后端依赖（pip index: $idx）..." -ForegroundColor Cyan
  & $venvPy -m pip install --disable-pip-version-check --no-input --no-warn-script-location -i $idx -r (Join-Path $root "backend\requirements.txt")
  if ($LASTEXITCODE -eq 0) { $commonInstalled = $true; break }
  Write-Warning "该源安装失败，尝试下一个源..."
}
if (-not $commonInstalled) {
  Write-Host "ERROR: 依赖安装失败。请检查网络，或用 -PipIndex 指定可用 PyPI 镜像。" -ForegroundColor Red
  if ($Gpu) { Write-Host "如 GPU 依赖无法下载，可继续使用默认 CPU：scripts\setup.ps1" -ForegroundColor Yellow }
  exit 4
}

# Phase 2: exactly one inference runtime.  Both CPU and GPU wheels install the
# same top-level `onnxruntime` package directory.  Installing overlays would
# leave whichever wheel was unpacked last — this bit us during testing: pip
# pulled the CPU wheel for RapidOCR after the GPU wheel and broke GPU access.
# Remove all runtime distributions, then install the selected one with
# --no-deps so the shared directory matches the selected provider set.
Write-Host "选择推理运行时：$runtimeLabel" -ForegroundColor Cyan
$oldErrorPreference = $ErrorActionPreference
$ErrorActionPreference = "Continue"  # pip writes "not installed" warnings to stderr; they are harmless here
foreach ($pkg in @("onnxruntime", "onnxruntime-gpu", "onnxruntime-directml")) {
  & $venvPy -m pip uninstall -y $pkg *> $null
}
$ErrorActionPreference = $oldErrorPreference
$runtimeInstalled = $false
foreach ($idx in $indexes) {
  & $venvPy -m pip install --disable-pip-version-check --no-input --no-warn-script-location --no-deps -i $idx -r (Join-Path $root $reqFile)
  if ($LASTEXITCODE -eq 0) { $runtimeInstalled = $true; break }
  Write-Warning "该源安装运行时失败，尝试下一个源..."
}
if (-not $runtimeInstalled) {
  Write-Host "ERROR: 推理运行时安装失败。请检查网络后重新运行 setup.ps1$(if ($Gpu) { ' -Gpu' })。" -ForegroundColor Red
  exit 4
}
Write-Host "运行时已就绪：$runtimeLabel" -ForegroundColor Green
if ($Gpu) {
  Write-Host "已选择 onnxruntime-gpu + CUDA 13 cuBLAS / runtime / cuDNN / NVRTC pip wheels。" -ForegroundColor Green
  Write-Host "如需切回 CPU：重新运行 scripts\setup.ps1（不带 -Gpu）。" -ForegroundColor DarkGray
}

if (-not $SkipModel) {
  Write-Host "下载并校验 LaMa 权重（约 208 MB，首次需几分钟）..." -ForegroundColor Cyan
  & $venvPy (Join-Path $root "scripts\fetch_model.py")
  if ($LASTEXITCODE -ne 0) {
    Write-Host "WARNING: 模型下载未完成。依赖已安装；稍后可单独运行 scripts\fetch-model.ps1。" -ForegroundColor Yellow
  }
}

Write-Host ""
Write-Host "安装完成。下一步：" -ForegroundColor Green
Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\start.ps1"
Write-Host "然后在 Chrome/Edge 打开 chrome://extensions 或 edge://extensions，启用开发者模式，选择“加载已解压的扩展”，选择："
Write-Host "  $(Join-Path $root 'extension')"
exit 0
