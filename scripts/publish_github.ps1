# Publish to github.com/ncurity-ns3/NcurityF5_VPN_Troubleshoot
# Prerequisites: gh auth login  (org write access)
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\publish_github.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\publish_github.ps1 -Version 1.9.0
#
# Versioning: docs/VERSIONING.md
# - Historical Git tags (v1.1.5–v1.6.0, etc.) are NEVER deleted or retagged.
# - Only create the remapped-axis current release (default: read from app/__init__.py).
# - Do not fabricate intermediate remapped tags (1.6.1–1.8.1); those exist in docs only.

param(
  [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$env:Path = "C:\Program Files\Git\cmd;C:\Program Files\GitHub CLI;" + $env:Path

$RepoName = "NcurityF5_VPN_Troubleshoot"
$Owner = "ncurity-ns3"
$Full = "$Owner/$RepoName"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

if (-not $Version) {
  $init = Get-Content -Raw -Encoding UTF8 "app\__init__.py"
  if ($init -match '__version__\s*=\s*"([^"]+)"') {
    $Version = $Matches[1]
  } else {
    throw "Cannot read __version__ from app/__init__.py"
  }
}

$Tag = "v$Version"
$NotesFile = "docs\releases\v$Version.md"
if (-not (Test-Path $NotesFile)) {
  throw "Missing release notes: $NotesFile"
}

Write-Host "Auth check..."
gh auth status

Write-Host "Repo $Full ..."
$exists = $true
try { gh repo view $Full | Out-Null } catch { $exists = $false }
if (-not $exists) {
  gh repo create $Full --public --description "F5 SSL VPN Troubleshoot Tool (Ncurity) — Edge Client 증상 점검·복구" --source . --remote origin --push
} else {
  if (-not (git remote get-url origin 2>$null)) {
    git remote add origin "https://github.com/$Full.git"
  }
  git push -u origin main
  git push origin --tags
}

Write-Host "Publishing remapped-axis release $Tag (historical tags left untouched)..."
$notes = Get-Content -Raw -Encoding UTF8 $NotesFile
$titleLine = (Get-Content -Encoding UTF8 $NotesFile | Select-Object -First 1) -replace '^#\s*', ''
if (-not $titleLine) { $titleLine = $Version }

gh release view $Tag -R $Full 2>$null | Out-Null
if ($LASTEXITCODE -eq 0) {
  Write-Host "Release $Tag already exists — skip create"
} else {
  # Prefer annotated tag if present; otherwise gh creates a release tag from HEAD
  gh release create $Tag -R $Full --title $titleLine --notes $notes --latest
  Write-Host "Created $Tag"
}

Write-Host "Done: https://github.com/$Full/releases/tag/$Tag"
Write-Host "Mapping table: docs/VERSIONING.md"
