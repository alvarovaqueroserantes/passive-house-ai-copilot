$ErrorActionPreference = "Stop"

$aiSvcRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$venvPath = Join-Path $aiSvcRoot ".venv-gpu"
$python = Join-Path $venvPath "Scripts\python.exe"

if (-not (Test-Path -LiteralPath $python)) {
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
        throw "Python 3.11 launcher 'py' is required to create .venv-gpu."
    }
    & py -3.11 -m venv $venvPath
    if ($LASTEXITCODE -ne 0) { throw "Could not create .venv-gpu with Python 3.11." }
}

Push-Location $aiSvcRoot
try {
    # Rebuild the regular locked environment first, then replace the two packages
    # that share import paths. Installing CPU and GPU ONNX Runtime together can
    # overwrite the CUDA binaries while still looking like a successful install.
    & $python -m pip uninstall --yes fastembed fastembed-gpu onnxruntime onnxruntime-gpu
    if ($LASTEXITCODE -ne 0) { throw "Could not remove prior FastEmbed/ONNX Runtime variants." }

    & $python -m pip install --disable-pip-version-check -r requirements.lock.txt
    if ($LASTEXITCODE -ne 0) { throw "Could not install the locked backend test environment." }

    & $python -m pip uninstall --yes fastembed onnxruntime
    if ($LASTEXITCODE -ne 0) { throw "Could not remove CPU FastEmbed/ONNX Runtime." }

    & $python -m pip install --disable-pip-version-check -r requirements-gpu-test.txt
    if ($LASTEXITCODE -ne 0) { throw "Could not install the optional CUDA test provider." }

    $providers = & $python -c "import onnxruntime as ort; assert callable(getattr(ort, 'preload_dlls', None)); ort.preload_dlls(); print(','.join(ort.get_available_providers()))"
    if ($LASTEXITCODE -ne 0) { throw "ONNX Runtime could not load the CUDA runtime libraries." }
    if ($providers -notmatch "(^|,)CUDAExecutionProvider(,|$)") {
        throw "CUDAExecutionProvider is not available (ONNX providers: $providers)."
    }
    Write-Host "GPU test environment ready: $providers"
    Write-Host "Run the local retrieval gate with PLATFORM_RAG_DEVICE=cuda; the standard suite remains CPU-only."
}
finally {
    Pop-Location
}
