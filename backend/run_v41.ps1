param(
    [string]$Dataset = '9ba46d4828cee3a9a036b86335c40423',
    [switch]$SkipBackfill,
    [int]$Limit = 0
)
$ErrorActionPreference = 'Stop'
$Python = Join-Path $PSScriptRoot '..\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) { throw 'Project .venv Python was not found.' }
Push-Location $PSScriptRoot
try {
    & $Python -c "import lightgbm, pypdfium2"
    if ($LASTEXITCODE -ne 0) {
        & $Python -m pip install -r requirements-v41.txt
        if ($LASTEXITCODE -ne 0) {
            Write-Warning 'Dependency installation failed. Running available calibration and backfill only; LightGBM results will not be fabricated.'
        }
    }
    $RunArgs = @('-u','-m','app.analysis.v41_pipeline','--dataset',$Dataset)
    if ($SkipBackfill) { $RunArgs += '--skip-backfill' }
    if ($Limit -gt 0) { $RunArgs += @('--limit', $Limit) }
    & $Python @RunArgs
    if ($LASTEXITCODE -ne 0) { throw "V4.1 pipeline failed with exit $LASTEXITCODE" }
} finally { Pop-Location }
