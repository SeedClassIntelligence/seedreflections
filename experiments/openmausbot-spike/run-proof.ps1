param([string]$NodePath = "node")

$proofRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
$scratch = [System.IO.Path]::Combine($proofRoot, "seed-openmaus-journey-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $scratch -ErrorAction Stop | Out-Null
$prior = $env:SEED_PROOF_SCRATCH
$env:SEED_PROOF_SCRATCH = $scratch
try {
    & $NodePath (Join-Path $PSScriptRoot "run-proof.mjs")
    $code = $LASTEXITCODE
} finally {
    if ($null -eq $prior) { Remove-Item Env:SEED_PROOF_SCRATCH -ErrorAction SilentlyContinue }
    else { $env:SEED_PROOF_SCRATCH = $prior }
    $resolved = [System.IO.Path]::GetFullPath($scratch)
    if (-not $resolved.StartsWith($proofRoot, [System.StringComparison]::OrdinalIgnoreCase) -or
        -not ([System.IO.Path]::GetFileName($resolved)).StartsWith("seed-openmaus-journey-")) {
        throw "Refusing to clean an unexpected proof directory"
    }
    $removed = $false
    for ($attempt = 0; $attempt -lt 12; $attempt++) {
        try {
            Remove-Item -LiteralPath $resolved -Recurse -Force -ErrorAction Stop
            $removed = $true
            break
        } catch {
            if ($attempt -eq 11) { throw }
            Start-Sleep -Milliseconds 500
        }
    }
    if (-not $removed) { throw "Proof directory cleanup was not confirmed" }
}
if ($code -ne 0) { exit $code }
