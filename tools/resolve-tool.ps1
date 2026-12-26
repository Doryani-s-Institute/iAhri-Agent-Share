<#
.SYNOPSIS
    Discover workspace and system CLI tools reliably across Process PATH, User/Machine Registry PATH, and workspace canonical paths.
.DESCRIPTION
    Distinguishes:
      - CALLABLE_VIA_PROCESS_PATH : visible directly in current session PATH
      - FOUND_IN_REGISTRY_PATH    : installed and in User/Machine PATH, but current session Process PATH is stale (restart/reload needed for bare command)
      - FOUND_IN_WORKSPACE_TOOLS  : installed in ./tools\, callable by explicit path even if not in PATH
      - NOT_INSTALLED             : not found in any checked location
      - SEARCH_INCOMPLETE         : no match and some PATH entries could not be inspected
    Never prints secrets or tokens.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Name,
    [switch]$Json
)

$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path

$catalog = @{
    'node' = @{ Exe = 'node.exe'; WorkspaceCandidates = @('tools\runtime\node\node.exe') }
    'node.exe' = @{ Exe = 'node.exe'; WorkspaceCandidates = @('tools\runtime\node\node.exe') }
    'gh' = @{
        Exe = 'gh.exe'
        WorkspaceCandidates = @('tools\.github-cli\bin\gh.exe')
    }
    'craft-planner-agent' = @{
        Exe = 'craft-planner-agent.exe'
        WorkspaceCandidates = @('tools\poe-kit\craft-planner-agent\craft-planner-agent.exe')
    }
    'pob-bridge' = @{
        Exe = 'pob_bridge.cmd'
        WorkspaceCandidates = @('tools\poe-kit\pob-bridge\pob_bridge.cmd')
    }
    'pob_bridge' = @{
        Exe = 'pob_bridge.cmd'
        WorkspaceCandidates = @('tools\poe-kit\pob-bridge\pob_bridge.cmd')
    }
    'passive-solver' = @{
        Exe = 'passive_solver.cmd'
        WorkspaceCandidates = @('tools\poe-kit\passive-solver\passive_solver.cmd')
    }
    'passive_solver' = @{
        Exe = 'passive_solver.cmd'
        WorkspaceCandidates = @('tools\poe-kit\passive-solver\passive_solver.cmd')
    }
    'render-card' = @{
        Exe = 'render-card.cmd'
        WorkspaceCandidates = @('tools\card-renderer\render-card.cmd')
    }
    'poemcp' = @{
        Exe = 'poemcp.exe'
        WorkspaceCandidates = @('tools\poe-kit\servers\Scripts\poemcp.exe')
    }
    'ffmpeg' = @{
        Exe = 'ffmpeg.exe'
        WorkspaceCandidates = @('tools\video-tools\ffmpeg\bin\ffmpeg.exe')
    }
    'ffprobe' = @{
        Exe = 'ffprobe.exe'
        WorkspaceCandidates = @('tools\video-tools\ffmpeg\bin\ffprobe.exe')
    }
    'mygo' = @{
        Exe = 'mygo.cmd'
        WorkspaceCandidates = @('tools\mygo\mygo.cmd')
    }
}

$key = $Name.Trim().ToLowerInvariant()
$entry = $catalog[$key]
$exeName = if ($entry) { $entry.Exe } else { $Name }

$foundPaths = [Collections.Generic.List[string]]::new()
$status = 'NOT_INSTALLED'
$resolved = $null
$hint = ''

# 1. Process PATH
$cmd = Get-Command -Name $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($cmd -and $cmd.Source -and (Test-Path -LiteralPath $cmd.Source)) {
    $resolved = $cmd.Source
    $status = 'CALLABLE_VIA_PROCESS_PATH'
    $foundPaths.Add($cmd.Source)
}

# 2. User + Machine Registry PATH
$regDirs = @()
foreach ($scope in @('User', 'Machine')) {
    $raw = [Environment]::GetEnvironmentVariable('Path', $scope)
    if ($raw) { $regDirs += ($raw -split ';' | Where-Object { $_ -and $_.Trim() }) }
}
$skippedDirs = [Collections.Generic.List[string]]::new()
foreach ($dir in ($regDirs | Select-Object -Unique)) {
    $dir = [Environment]::ExpandEnvironmentVariables($dir.Trim().Trim('"'))
    if (-not $dir) { continue }
    try {
        if (-not (Test-Path -LiteralPath $dir -PathType Container -ErrorAction Stop)) { continue }
        $cand = Join-Path $dir $exeName
        $exists = Test-Path -LiteralPath $cand -PathType Leaf -ErrorAction Stop
    } catch [System.UnauthorizedAccessException], [System.Management.Automation.DriveNotFoundException], [System.IO.IOException], [System.ArgumentException] {
        $skippedDirs.Add($dir)
        continue
    }
    if ($exists) {
        if (-not $foundPaths.Contains($cand)) { $foundPaths.Add($cand) }
        if (-not $resolved) {
            $resolved = $cand
            $status = 'FOUND_IN_REGISTRY_PATH'
            $hint = "Found in Registry PATH ($cand) but missing from current Process PATH; call by full path or restart host session."
        }
    }
}

# 3. Workspace canonical paths
if ($entry) {
    foreach ($rel in $entry.WorkspaceCandidates) {
        $cand = Join-Path $workspace $rel
        if (Test-Path -LiteralPath $cand) {
            if (-not $foundPaths.Contains($cand)) { $foundPaths.Add($cand) }
            if (-not $resolved -or $exeName -eq 'node.exe') {
                $resolved = $cand
                $status = 'FOUND_IN_WORKSPACE_TOOLS'
                $hint = "Found in workspace tools ($cand); call by explicit path."
            }
        }
    }
}

if (-not $resolved) {
    $hint = "Executable '$exeName' not found in Process PATH, Registry PATH, or workspace tools catalog."
}

if ($skippedDirs.Count -and -not $resolved) {
    $status = 'SEARCH_INCOMPLETE'
    $hint = "No match in accessible paths. Could not inspect $($skippedDirs.Count) PATH entries."
}

$result = [ordered]@{
    name        = $Name
    status      = $status
    path        = $resolved
    all_matches = @($foundPaths)
    skipped_path_count = $skippedDirs.Count
    hint        = $hint
}

if ($Json) {
    $result | ConvertTo-Json -Depth 4
} else {
    Write-Output "$($result.status) | $($result.path) | $($result.hint)"
}

if (-not $resolved) { exit 1 }
exit 0
