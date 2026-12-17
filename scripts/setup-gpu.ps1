#requires -Version 5.1
<#
.SYNOPSIS
Install the NVIDIA CUDA 13 GPU runtime into the project .venv and fetch the model.
.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts\setup-gpu.ps1
powershell -ExecutionPolicy Bypass -File scripts\setup-gpu.ps1 -SkipModel
#>
& (Join-Path $PSScriptRoot "setup.ps1") -Gpu @args
exit $LASTEXITCODE
