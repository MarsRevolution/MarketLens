param(
    [string]$Wheel = "",
    [ValidateSet("Aliyun", "Official")]
    [string]$Source = "Aliyun"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".cache\kit-env\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "KiT environment not found: $python. Prepare KiT first."
}
# Keep the CUDA wheel and temporary files on the project drive, and install
# into the KiT venv only. It may inherit CPU torch from the base interpreter.
$cache = Join-Path $root ".cache\kit-pip"
$wheelhouse = Join-Path $root ".cache\kit-wheelhouse"
New-Item -ItemType Directory -Path $cache -Force | Out-Null
New-Item -ItemType Directory -Path $wheelhouse -Force | Out-Null
$env:PIP_CACHE_DIR = $cache
$env:TEMP = $cache
$env:TMP = $cache
$filename = "torch-2.5.1+cu124-cp310-cp310-win_amd64.whl"
$savedWheel = Join-Path $wheelhouse $filename
$probe = "import pathlib,sys,torch; assert tuple(map(int,torch.__version__.split('+')[0].split('.')[:2])) >= (2,4), 'KiT requires torch >= 2.4'; assert pathlib.Path(torch.__file__).resolve().is_relative_to(pathlib.Path(sys.prefix).resolve()), 'torch must be installed inside KiT'; assert torch.cuda.is_available(), 'CUDA unavailable'; x=torch.randn((256,256),device='cuda'); y=x@x; torch.cuda.synchronize(); print('torch:',torch.__version__,'CUDA:',torch.version.cuda,'GPU:',torch.cuda.get_device_name(0),'tensor:',y.device)"
if (-not $Wheel) {
    & $python -c $probe
    if ($LASTEXITCODE -eq 0) {
        Write-Host "KiT CUDA environment already works; no download needed."
        exit 0
    }
}
if ($Wheel) {
    $Wheel = (Resolve-Path -LiteralPath $Wheel).Path
    if ((Split-Path -Leaf $Wheel) -ne $filename) {
        throw "Expected the pinned Windows CPython 3.10 wheel: $filename"
    }
    if ($Wheel -ne $savedWheel) {
        Copy-Item -LiteralPath $Wheel -Destination $savedWheel -Force
    }
} elseif (-not (Test-Path -LiteralPath $savedWheel)) {
    Write-Host "Downloading pinned CUDA wheel to $wheelhouse ($Source)"
    if ($Source -eq "Aliyun") {
        & $python -m pip download --no-deps --no-index --find-links https://mirrors.aliyun.com/pytorch-wheels/cu124/ --dest $wheelhouse "torch==2.5.1+cu124"
    } else {
        & $python -m pip download --no-deps --index-url https://download.pytorch.org/whl/cu124 --dest $wheelhouse "torch==2.5.1+cu124"
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $savedWheel)) {
        throw "CUDA wheel download failed. Run from a network-enabled PowerShell, use -Source Official, or provide the wheel with -Wheel."
    }
}
& $python -m pip install --no-index --ignore-installed --no-deps $savedWheel
if ($LASTEXITCODE -ne 0) {
    throw "CUDA PyTorch installation failed. Check the retained wheel and KiT environment."
}
& $python -c $probe
if ($LASTEXITCODE -ne 0) {
    throw "PyTorch installed, but CUDA tensor verification failed."
}
Write-Host "KiT CUDA verified. Retained wheel: $savedWheel"
Write-Host "New forecast and replay tasks default to CUDA."
