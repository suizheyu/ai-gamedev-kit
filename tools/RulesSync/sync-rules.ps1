# Sync personal rules from ai-gamedev-kit to Cursor / Devin / Claude Code.
# Source of truth: <DevKit>\AGENTS.md and <DevKit>\agents\*.md. Edit those, then run this.
# ASCII only on purpose: Windows PowerShell 5.1 reads BOM-less .ps1 as ANSI.
$ErrorActionPreference = 'Stop'
$kit = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$utf8 = New-Object System.Text.UTF8Encoding($false)
$src = Join-Path $kit 'AGENTS.md'
$srcSlash = $src -replace '\\', '/'
$body = [IO.File]::ReadAllText($src, $utf8)
$banner = "<!-- Generated from $srcSlash by tools/RulesSync/sync-rules.ps1. Edit the source, not this file. -->`n`n"

function Write-Utf8([string]$path, [string]$text) {
    $dir = Split-Path $path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
    [IO.File]::WriteAllText($path, $text.Replace("`r`n", "`n"), $utf8)
    Write-Host "  -> $path"
}

Write-Host "Source: $src"

# Devin: global rules file.
Write-Utf8 (Join-Path $env:APPDATA 'Devin\AGENTS.md') ($banner + $body)

# Cursor: always-apply rule inside DevKit, loaded via the dual-root workspace.
$front = "---`ndescription: Personal rules shared by Cursor / Devin / Claude Code (generated from DevKit AGENTS.md)`nalwaysApply: true`n---`n`n"
Write-Utf8 (Join-Path $kit '.cursor\rules\personal-agents.mdc') ($front + $banner + $body)

# Claude Code: native @import, so the entry only points at the source.
$entry = "# Personal rules entry, managed by ai-gamedev-kit tools/RulesSync. Edit the source, not this file.`n`n@$srcSlash`n"
Write-Utf8 (Join-Path $env:USERPROFILE '.claude\CLAUDE.md') $entry

# Subagent profiles: Devin and Claude Code share the same frontmatter format.
Get-ChildItem (Join-Path $kit 'agents') -Filter *.md | ForEach-Object {
    $text = [IO.File]::ReadAllText($_.FullName, $utf8)
    Write-Utf8 (Join-Path $env:APPDATA "Devin\agents\$($_.Name)") $text
    Write-Utf8 (Join-Path $env:USERPROFILE ".claude\agents\$($_.Name)") $text
}

Write-Host 'Done.'
