param(
    [string]$Dataset = 'b9ff75002542be27e8b605f799f02a44',
    [ValidateRange(0,2000)][int]$LlmLimit = 20,
    [switch]$ProbeOnly
)
$ErrorActionPreference = 'Stop'
$Python = Join-Path $PSScriptRoot '..\.venv\Scripts\python.exe'
Push-Location $PSScriptRoot
try {
    if ($ProbeOnly) {
        & $Python -u -m app.analysis.v43_api_probe
        if ($LASTEXITCODE -ne 0) { throw 'API probe failed; see diagnostic category above.' }
        return
    }
    & $Python -u -m app.analysis.v43_prefill --dataset $Dataset --limit $LlmLimit --require-events
    if ($LASTEXITCODE -eq 2) { throw 'No validated LLM events. Diagnose API access first; replay skipped.' }
    if ($LASTEXITCODE -ne 0) { throw 'V4.3 prefill failed.' }
    & $Python -u -m app.analysis.quality_evaluate --dataset $Dataset --event-mode v43_cached
    if ($LASTEXITCODE -ne 0) { throw 'V4.3 replay failed.' }
} finally { Pop-Location }
