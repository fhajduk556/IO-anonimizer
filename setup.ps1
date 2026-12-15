# Jednorazowa instalacja na Windows z kartą NVIDIA: środowisko Pythona, biblioteki CUDA, modele.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) { py -3.12 -m venv .venv }
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -r requirements.txt

# faster-whisper ciągnie CPU-owy onnxruntime, który nadpisuje wersję GPU – zostawiamy tylko GPU
& $py -m pip uninstall -y onnxruntime onnxruntime-gpu
& $py -m pip install "onnxruntime-gpu[cuda,cudnn]>=1.20"

# CTranslate2 (Whisper) korzysta z cuBLAS 12 i cuDNN 9
& $py -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"

& $py -m app.cli models
& $py -m app.cli check
Write-Host "`nGotowe. Uruchom: .\run.ps1" -ForegroundColor Green
