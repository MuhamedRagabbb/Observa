# Creates a reviewer sign-in token only. No API keys or service settings are touched.
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$reviewDir = Join-Path $repoRoot 'apps/review-service'
$reviewersFile = Join-Path $reviewDir 'reviewers.json'
$tokenFile = Join-Path $reviewDir '.env.local-reviewer'
$testTokenFile = Join-Path $reviewDir '.env.test'

function Get-TokenHash([string]$Value) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Value)) }
    finally { $sha.Dispose() }
    return [BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()
}

function Read-LocalToken([string]$Path, [string]$Name) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $prefix = "$Name="
    foreach ($line in [IO.File]::ReadAllLines($Path)) {
        if ($line.StartsWith($prefix, [StringComparison]::Ordinal)) {
            return $line.Substring($prefix.Length).Trim()
        }
    }
    return $null
}

if (Test-Path -LiteralPath $reviewersFile) {
    # A second run shows the existing local reviewer token instead of replacing the identity.
    $token = Read-LocalToken $tokenFile 'REVIEWER_TOKEN'
    if (-not $token) { $token = Read-LocalToken $testTokenFile 'TEST_REVIEWER_TOKEN' }
    if (-not $token) {
        throw 'A reviewer already exists, but its plain token is not in .env.local-reviewer or .env.test. Nothing was changed.'
    }
    try { $directory = Get-Content -LiteralPath $reviewersFile -Raw | ConvertFrom-Json }
    catch { throw 'reviewers.json is invalid JSON. Nothing was changed.' }
    $hash = Get-TokenHash $token
    $matching = @($directory.reviewers | Where-Object {
        @($_.roles) -contains 'reviewer' -and $_.token_sha256 -eq $hash
    })
    if (-not $matching) { throw 'The saved token does not match a reviewer in reviewers.json. Nothing was changed.' }
    Write-Host "Reviewer token: $token"
    Write-Host 'Use it on http://127.0.0.1:8095/ui/login. Keep it private.'
    return
}
if (Test-Path -LiteralPath $tokenFile) {
    throw '.env.local-reviewer exists without reviewers.json. Nothing was changed.'
}

$bytes = New-Object byte[] 32
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
$token = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')

$hash = Get-TokenHash $token

$reviewers = @{
    reviewers = @(@{
        reviewer_id = 'rev-demo'
        display_name = 'Demo SRE reviewer'
        roles = @('reviewer', 'viewer')
        token_sha256 = $hash
    })
}
$utf8 = New-Object Text.UTF8Encoding($false)
try {
    [IO.File]::WriteAllText($reviewersFile, (($reviewers | ConvertTo-Json -Depth 5) + [Environment]::NewLine), $utf8)
    [IO.File]::WriteAllText($tokenFile, ("REVIEWER_TOKEN=$token" + [Environment]::NewLine), $utf8)
} catch {
    Remove-Item -LiteralPath $reviewersFile, $tokenFile -ErrorAction SilentlyContinue
    throw
}

Write-Host "Reviewer token: $token"
Write-Host 'Use it on http://127.0.0.1:8095/ui/login. It is also saved in apps/review-service/.env.local-reviewer. Keep it private.'
Write-Host 'No Groq API keys, service tokens, or other settings were created or changed.'
