param(
    [string]$Dataset = 'b9ff75002542be27e8b605f799f02a44',
    [ValidateRange(0,2000)][int]$LlmLimit = 30
)
$ErrorActionPreference = 'Stop'
$Python = Join-Path $PSScriptRoot '..\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) { throw 'Project .venv Python was not found.' }
Push-Location $PSScriptRoot
try {
    & $Python -u -m app.analysis.llm_history_prefill --dataset $Dataset --limit $LlmLimit
    if ($LASTEXITCODE -ne 0) { throw 'LLM prefill failed. Check API configuration.' }
    & $Python -u -m app.analysis.quality_evaluate --dataset $Dataset --cached-llm
    if ($LASTEXITCODE -ne 0) { throw 'V4.2 evaluation failed.' }
} finally { Pop-Location }
