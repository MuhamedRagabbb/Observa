# One-time setup for the review service's local credentials. Groq keys stay user-managed.
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$reviewDir = Join-Path $repoRoot 'apps/review-service'
$reviewEnvPath = Join-Path $reviewDir '.env'
$reviewEnvExample = Join-Path $reviewDir '.env.example'
$reviewersPath = Join-Path $reviewDir 'reviewers.json'
$utf8 = New-Object Text.UTF8Encoding($false)

function New-LocalToken {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Get-TokenHash([string]$Value) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Value)) }
    finally { $sha.Dispose() }
    return [BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()
}

function Get-EnvValue([string]$Path, [string]$Name) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    foreach ($line in [IO.File]::ReadAllLines($Path)) {
        if ($line -match "^\s*$([regex]::Escape($Name))=(.*)$") {
            return $Matches[1].Trim().Trim('"', "'")
        }
    }
    return $null
}

function Set-EnvValue([string]$Content, [string]$Name, [string]$Value) {
    $line = "$Name=$Value"
    $pattern = "(?m)^$([regex]::Escape($Name))=.*$"
    if ([regex]::IsMatch($Content, $pattern)) {
        return [regex]::Replace($Content, $pattern, [System.Text.RegularExpressions.MatchEvaluator]{ param($m) $line })
    }
    return $Content.TrimEnd() + [Environment]::NewLine + $line + [Environment]::NewLine
}

if (-not (Test-Path -LiteralPath $reviewEnvExample -PathType Leaf)) {
    throw 'apps/review-service/.env.example is missing.'
}
$reviewEnv = if (Test-Path -LiteralPath $reviewEnvPath -PathType Leaf) {
    [IO.File]::ReadAllText($reviewEnvPath)
} else {
    [IO.File]::ReadAllText($reviewEnvExample)
}

$serviceToken = Get-EnvValue $reviewEnvPath 'SERVICE_TOKEN'
$serviceHash = Get-EnvValue $reviewEnvPath 'SERVICE_TOKEN_SHA256'
if (-not $serviceToken -and $serviceHash) {
    throw 'SERVICE_TOKEN_SHA256 exists without SERVICE_TOKEN. Restore the original token before running setup.'
}
if (-not $serviceToken) { $serviceToken = New-LocalToken }
if ($serviceHash -and $serviceHash -ne (Get-TokenHash $serviceToken)) {
    throw 'SERVICE_TOKEN and SERVICE_TOKEN_SHA256 do not match. Nothing was changed.'
}
$reviewEnv = Set-EnvValue $reviewEnv 'SERVICE_TOKEN' $serviceToken
$reviewEnv = Set-EnvValue $reviewEnv 'SERVICE_TOKEN_SHA256' (Get-TokenHash $serviceToken)

$viewerToken = Get-EnvValue $reviewEnvPath 'F5_VIEWER_TOKEN'
$directory = $null
if (Test-Path -LiteralPath $reviewersPath -PathType Leaf) {
    $directory = [IO.File]::ReadAllText($reviewersPath) | ConvertFrom-Json
    if (-not $directory.reviewers) { throw 'reviewers.json has no reviewers array.' }
}
$existingViewer = @()
if ($directory) {
    $existingViewer = @($directory.reviewers | Where-Object { $_.reviewer_id -eq 'svc-f5-memory' })
}
if (-not $viewerToken -and $existingViewer.Count) {
    throw 'svc-f5-memory exists without F5_VIEWER_TOKEN. Restore its token before running setup.'
}
if (-not $viewerToken) { $viewerToken = New-LocalToken }
if ($existingViewer.Count -and $existingViewer[0].token_sha256 -ne (Get-TokenHash $viewerToken)) {
    throw 'F5_VIEWER_TOKEN does not match svc-f5-memory. Nothing was changed.'
}
$reviewEnv = Set-EnvValue $reviewEnv 'F5_VIEWER_TOKEN' $viewerToken
$sessionSecret = Get-EnvValue $reviewEnvPath 'SESSION_SECRET'
if (-not $sessionSecret) { $reviewEnv = Set-EnvValue $reviewEnv 'SESSION_SECRET' (New-LocalToken) }

$reviewerEntries = @()
if ($directory) {
    $reviewerEntries = @($directory.reviewers | Where-Object { @($_.roles) -contains 'reviewer' })
    if ($reviewerEntries.Count -eq 0) { throw 'reviewers.json has no reviewer identity. Nothing was changed.' }
}
if ($directory -and $serviceHash -and $viewerToken -and $existingViewer.Count -gt 0 -and
        $sessionSecret -and $reviewerEntries.Count -gt 0) {
    Write-Host 'Existing review credentials verified; no files changed.'
    return
}

# Generate the human reviewer token with the existing helper on a fresh clone.
if (-not $directory) {
    & (Join-Path $PSScriptRoot 'create-reviewer-token.ps1')
    $directory = [IO.File]::ReadAllText($reviewersPath) | ConvertFrom-Json
}

if (-not $existingViewer.Count) {
    $directory.reviewers = @($directory.reviewers) + @([pscustomobject]@{
        reviewer_id = 'svc-f5-memory'
        display_name = 'F5 memory adapter (read-only)'
        roles = @('viewer')
        token_sha256 = Get-TokenHash $viewerToken
    })
    [IO.File]::WriteAllText($reviewersPath, (($directory | ConvertTo-Json -Depth 10) + [Environment]::NewLine), $utf8)
}

[IO.File]::WriteAllText($reviewEnvPath, $reviewEnv, $utf8)
Write-Host 'Review credentials are ready. Add Groq keys to F2 and F3, then run: docker compose up --build -d'
Write-Host 'On a fresh clone, the reviewer token is shown above and saved in apps/review-service/.env.local-reviewer.'
