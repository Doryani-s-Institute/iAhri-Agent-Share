<#
.SYNOPSIS
    Unified template search, resolution, and registry validation tool for the workspace.
.DESCRIPTION
    Searches templates/registry.json and enforces asset boundaries across
    reusable templates, archived samples, and delivered outputs.
    Exit codes:
      0 = EXACT_MATCH / UNIQUE_MATCH / VALIDATE_OK
      1 = NOT_FOUND / VALIDATE_FAILED
      2 = AMBIGUOUS (multiple reasonable candidates -> ask user)
      3 = REFERENCE_ONLY (matched reference sample only -> do not edit as template)
#>
[CmdletBinding()]
param(
    [string]$Query = '',
    [string]$Category = '',
    [string]$Game = '',
    [switch]$IncludeReference,
    [switch]$ValidateRegistry,
    [switch]$RequireAssets,
    [switch]$Json,
    [string]$RegistryPath = '',
    [string]$WorkspaceRoot = ''
)

$ErrorActionPreference = 'Stop'
if ($WorkspaceRoot) {
    if (-not (Test-Path -LiteralPath $WorkspaceRoot -PathType Container)) {
        throw "Workspace root not found: $WorkspaceRoot"
    }
    $workspaceRoot = (Resolve-Path -LiteralPath $WorkspaceRoot).ProviderPath
}
else {
    $workspaceRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
}
if (-not $RegistryPath) {
    $RegistryPath = Join-Path $workspaceRoot 'templates\registry.json'
}

function Read-Utf8Json {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Registry file not found: $Path"
    }
    $raw = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    $raw = $raw.TrimStart([char]0xFEFF)
    return ($raw | ConvertFrom-Json)
}

function Normalize-Token {
    param([string]$Text)
    if ($null -eq $Text) { return '' }
    return ($Text.Trim().Replace('\', '/').ToLowerInvariant())
}

function Strip-KnownExt {
    param([string]$Text)
    return ($Text -replace '\.(png|jpg|jpeg|webp|html|htm|json|mp4|mjs|ps1|cmd)$', '')
}

function Resolve-RelPath {
    param([string]$Rel)
    if (-not $Rel) { return $null }
    return (Join-Path $workspaceRoot ($Rel.Replace('/', '\')))
}

function Test-RelPathExists {
    param([string]$Rel)
    if (-not $Rel) { return $false }
    $abs = Resolve-RelPath -Rel $Rel
    if (-not $abs) { return $false }
    return (Test-Path -LiteralPath $abs -PathType Leaf)
}

function Test-IsReadOnlyArchive {
    param($Item)
    $assetRole = if ($Item.PSObject.Properties.Name -contains 'asset_role') { Normalize-Token ([string]$Item.asset_role) } else { '' }
    $reusable = if ($Item.PSObject.Properties.Name -contains 'reusable') { [bool]$Item.reusable } else { $false }
    $sourceNorm = if ($Item.PSObject.Properties.Name -contains 'source_path') { Normalize-Token ([string]$Item.source_path) } else { '' }
    if (-not $reusable) { return $true }
    if ($assetRole -eq 'reference_sample') { return $true }
    if ($sourceNorm -like 'templates/archive/*') { return $true }
    return $false
}

function Get-RequiredAssetPaths {
    param($Item)
    $paths = New-Object System.Collections.Generic.List[string]
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    $addPath = {
        param([string]$Rel)
        if (-not $Rel) { return }
        $norm = $Rel.Trim().Replace('\', '/')
        if ($norm -and $seen.Add($norm)) {
            $paths.Add($norm)
        }
    }

    foreach ($prop in @('source_path', 'outro_path', 'spec_path', 'html_template_path')) {
        if ($Item.PSObject.Properties.Name -contains $prop) {
            & $addPath ([string]$Item.$prop)
        }
    }

    if ($Item.PSObject.Properties.Name -contains 'required_assets' -and $Item.required_assets) {
        foreach ($req in @($Item.required_assets)) {
            & $addPath ([string]$req)
        }
    }

    # Personal bumper splicing script depends on sibling intro.mp4, outro.mp4, and shared timeline.ps1
    $sourceNorm = if ($Item.PSObject.Properties.Name -contains 'source_path') { Normalize-Token ([string]$Item.source_path) } else { '' }
    $categoryNorm = if ($Item.PSObject.Properties.Name -contains 'category') { Normalize-Token ([string]$Item.category) } else { '' }
    $idNorm = if ($Item.PSObject.Properties.Name -contains 'id') { Normalize-Token ([string]$Item.id) } else { '' }
    if ($idNorm -eq 'video/bumper-personal-legacy' -or ($categoryNorm -eq 'video-bumper' -and $sourceNorm -like '*/assemble.ps1')) {
        $sourceRel = ([string]$Item.source_path).Trim().Replace('\', '/')
        $slashIdx = $sourceRel.LastIndexOf('/')
        $sourceDir = if ($slashIdx -gt 0) { $sourceRel.Substring(0, $slashIdx) } else { '' }
        if ($sourceDir) {
            & $addPath "$sourceDir/intro.mp4"
            & $addPath "$sourceDir/outro.mp4"
        }
        else {
            & $addPath 'intro.mp4'
            & $addPath 'outro.mp4'
        }
        & $addPath 'tools/video-tools/timeline.ps1'
    }

    return ,([string[]]$paths.ToArray())
}

function Get-AssetReadiness {
    param($Item)
    $readOnly = Test-IsReadOnlyArchive -Item $Item
    $required = Get-RequiredAssetPaths -Item $Item
    $missing = New-Object System.Collections.Generic.List[string]
    foreach ($rel in $required) {
        if (-not (Test-RelPathExists -Rel $rel)) {
            $missing.Add($rel)
        }
    }

    $previewPath = if ($Item.PSObject.Properties.Name -contains 'preview_path' -and $Item.preview_path) {
        ([string]$Item.preview_path).Trim().Replace('\', '/')
    }
    else { '' }
    $hasPreviewPath = [bool]$previewPath
    $previewReady = if ($hasPreviewPath) { Test-RelPathExists -Rel $previewPath } else { $false }
    $missingPreview = if ($hasPreviewPath -and -not $previewReady) { $previewPath } else { '' }

    $assetReady = $false
    $assetStatus = 'missing_assets'

    if ($readOnly) {
        $assetReady = $false
        $assetStatus = if ($missing.Count -eq 0 -and $required.Count -gt 0) { 'reference_only' } else { 'reference_missing' }
    }
    elseif ($required.Count -eq 0 -or $missing.Count -gt 0) {
        $assetReady = $false
        $assetStatus = 'missing_assets'
    }
    elseif ($hasPreviewPath -and -not $previewReady) {
        $assetReady = $true
        $assetStatus = 'ready_without_preview'
    }
    else {
        $assetReady = $true
        $assetStatus = 'ready'
    }

    return [ordered]@{
        asset_ready     = $assetReady
        asset_status    = $assetStatus
        read_only       = $readOnly
        preview_ready   = $previewReady
        required_assets = [string[]]$required
        missing_assets  = [string[]]$missing.ToArray()
        missing_preview = $missingPreview
    }
}

function Add-ReadinessWarnings {
    param(
        [Parameter(Mandatory)]$Candidate,
        [Parameter(Mandatory)][AllowEmptyCollection()][System.Collections.Generic.List[string]]$Warnings
    )
    if ($Candidate.read_only) {
        $Warnings.Add("Template '$($Candidate.id)' is archived/read-only ($($Candidate.asset_status)) and cannot be edited or reused as an active template.")
    }
    elseif (-not $Candidate.asset_ready) {
        $missingText = if ($Candidate.missing_assets -and $Candidate.missing_assets.Count -gt 0) { $Candidate.missing_assets -join ', ' } else { 'unknown required asset(s)' }
        $Warnings.Add("Template '$($Candidate.id)' is not asset-ready ($($Candidate.asset_status)); missing required asset(s): $missingText.")
    }
    elseif ($Candidate.asset_status -eq 'ready_without_preview' -and $Candidate.missing_preview) {
        $Warnings.Add("Template '$($Candidate.id)' is ready to use, but its preview asset is missing: $($Candidate.missing_preview).")
    }
}

function Write-Result {
    param(
        [Parameter(Mandatory = $true)][hashtable]$Payload,
        [Parameter(Mandatory = $true)][int]$ExitCode
    )
    if ($Json) {
        $jsonText = $Payload | ConvertTo-Json -Depth 8
        Write-Output $jsonText
    }
    else {
        Write-Host ("Status : {0}" -f $Payload.status)
        Write-Host ("Action : {0}" -f $Payload.action)
        Write-Host ("Reason : {0}" -f $Payload.reason)
        if ($Payload.selected) {
            Write-Host ("Selected: {0} ({1})" -f $Payload.selected.id, $Payload.selected.name)
            Write-Host ("Source  : {0}" -f $Payload.selected.source_path)
            if ($Payload.selected.asset_status) {
                Write-Host ("Ready   : {0} ({1})" -f $Payload.selected.asset_ready, $Payload.selected.asset_status)
            }
            if ($Payload.selected.preview_path) {
                Write-Host ("Preview : {0}" -f $Payload.selected.preview_path)
            }
            if ($Payload.selected.entrypoint) {
                Write-Host ("Entry   : {0}" -f $Payload.selected.entrypoint)
            }
        }
        if ($Payload.candidates -and $Payload.candidates.Count -gt 0) {
            Write-Host "Candidates:"
            foreach ($c in $Payload.candidates) {
                Write-Host ("  - [{0}] {1} | role={2} | status={3} | ready={4} ({5}) | source={6}" -f $c.id, $c.name, $c.asset_role, $c.status, $c.asset_ready, $c.asset_status, $c.source_path)
            }
        }
        if ($Payload.warnings -and $Payload.warnings.Count -gt 0) {
            Write-Host "Warnings:"
            foreach ($w in $Payload.warnings) {
                Write-Host ("  ! {0}" -f $w)
            }
        }
        if ($Payload.errors -and $Payload.errors.Count -gt 0) {
            Write-Host "Errors:"
            foreach ($e in $Payload.errors) {
                Write-Host ("  x {0}" -f $e)
            }
        }
    }
    exit $ExitCode
}

$registry = Read-Utf8Json -Path $RegistryPath
$searchedDirs = @()
if ($registry.boundaries -and $registry.boundaries.template_sources) {
    $searchedDirs = @($registry.boundaries.template_sources)
}

if ($ValidateRegistry) {
    $pending = New-Object System.Collections.Generic.List[string]
    $errors = New-Object System.Collections.Generic.List[string]
    $seenIds = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    $pathProps = @('source_path', 'preview_path', 'spec_path', 'html_template_path', 'outro_path')

    foreach ($t in @($registry.templates)) {
        if (-not $t.id) {
            $errors.Add('Template entry missing id.')
            continue
        }
        if (-not $seenIds.Add([string]$t.id)) {
            $errors.Add("Duplicate template id: $($t.id)")
        }
        $checkedPaths = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
        foreach ($prop in $pathProps) {
            if ($t.PSObject.Properties.Name -contains $prop) {
                $val = [string]$t.$prop
                if ($val) {
                    $normVal = $val.Trim().Replace('\', '/')
                    [void]$checkedPaths.Add($normVal)
                    if (-not (Test-RelPathExists -Rel $normVal)) {
                        if (($normVal -like 'templates/archive/*' -or $normVal -match '\.(png|jpe?g|webp|mp4|mov|gif)$') -and !$RequireAssets) { $pending.Add($normVal); continue }
                        $errors.Add("Missing $prop for [$($t.id)]: $normVal")
                    }
                }
            }
        }
        if ($t.PSObject.Properties.Name -contains 'additional_previews') {
            foreach ($preview in $t.additional_previews) {
                if (-not (Test-RelPathExists -Rel $preview)) {
                    if ($RequireAssets) { $errors.Add("Missing preview for [$($t.id)]: $preview") }
                    else { $pending.Add($preview) }
                }
            }
        }
        foreach ($dep in (Get-RequiredAssetPaths -Item $t)) {
            if (-not $checkedPaths.Add($dep)) { continue }
            if (-not (Test-RelPathExists -Rel $dep)) {
                if (($dep -like 'templates/archive/*' -or $dep -match '\.(png|jpe?g|webp|mp4|mov|gif)$') -and !$RequireAssets) { $pending.Add($dep); continue }
                $errors.Add("Missing dependency for [$($t.id)]: $dep")
            }
        }
    }

    foreach ($r in @($registry.reference_samples)) {
        if (-not $r.id) {
            $errors.Add('Reference sample entry missing id.')
            continue
        }
        if (-not $seenIds.Add([string]$r.id)) {
            $errors.Add("Duplicate id across registry: $($r.id)")
        }
        foreach ($prop in @('source_path', 'preview_path')) {
            if ($r.PSObject.Properties.Name -contains $prop) {
                $val = [string]$r.$prop
                if ($val) {
                    $abs = Resolve-RelPath -Rel $val
                    if (-not (Test-Path -LiteralPath $abs)) {
                        if (($val -like "templates/archive/*" -or $val -match '\.(png|jpe?g|webp|mp4|mov|gif)$') -and !$RequireAssets) { $pending.Add($val); continue }
                        $errors.Add("Missing $prop for reference [$($r.id)]: $val")
                    }
                }
            }
        }
    }

    # Cross-check plates-spec.json plates are all registered
    $platesSpecAbs = Resolve-RelPath -Rel 'templates/card/poe2-subtitle-plates/plates-spec.json'
    if (Test-Path -LiteralPath $platesSpecAbs -PathType Leaf) {
        $platesSpec = Read-Utf8Json -Path $platesSpecAbs
        foreach ($p in @($platesSpec)) {
            $expectedId = "subtitle-plate/$($p.slug)"
            if (-not $seenIds.Contains($expectedId)) {
                $errors.Add("Subtitle plate from plates-spec.json missing in templates/registry.json: $expectedId")
            }
        }
    }

    # Enforce zero Project output/ back-references in templates
    foreach ($t in @($registry.templates)) {
        foreach ($prop in @('source_path', 'preview_path', 'spec_path', 'html_template_path', 'outro_path')) {
            if ($t.PSObject.Properties.Name -contains $prop) {
                $val = [string]$t.$prop
                if ($val -and ($val -match '^Project output/')) {
                    $errors.Add("Template [$($t.id)] $prop must NOT reference Project output/: $val")
                }
            }
        }
    }

    # Cross-check card-renderer templates are all registered
    $cardIndexAbs = Resolve-RelPath -Rel 'tools/card-renderer/templates/index.mjs'
    if (Test-Path -LiteralPath $cardIndexAbs -PathType Leaf) {
        $cardSrc = [System.IO.File]::ReadAllText($cardIndexAbs, [System.Text.Encoding]::UTF8)
        foreach ($tplKey in @('gear-small', 'gear-large', 'skill-large', 'skill-small', 'skill-links', 'summary', 'compare')) {
            if ($cardSrc -notmatch [regex]::Escape($tplKey)) {
                $errors.Add("card-renderer templates/index.mjs missing expected template key: $tplKey")
            }
            if (-not $seenIds.Contains("card/$tplKey")) {
                $errors.Add("card-renderer template missing in templates/registry.json: card/$tplKey")
            }
        }
    }

    $ok = ($errors.Count -eq 0)
    $payload = @{
        status               = if ($ok) { 'VALIDATE_OK' } else { 'VALIDATE_FAILED' }
        action               = if ($ok) { 'NONE' } else { 'FIX_REGISTRY' }
        reason               = if ($ok) { "Validated $($registry.templates.Count) reusable templates and $($registry.reference_samples.Count) archived samples with 0 errors (zero Project output/ back-references)." } else { "Found $($errors.Count) registry validation error(s)." }
        searched_registry    = 'templates/registry.json'
        template_count       = @($registry.templates).Count
        pending_assets = @($pending | Sort-Object -Unique)
        reference_count      = @($registry.reference_samples).Count
        pending_count        = @($registry.pending_confirmation).Count
        errors               = @($errors)
    }
    Write-Result -Payload $payload -ExitCode $(if ($ok) { 0 } else { 1 })
}

function Match-Category {
    param($Item, [string]$CatFilter)
    if (-not $CatFilter) { return $true }
    $cf = Normalize-Token $CatFilter
    $itemCat = Normalize-Token ([string]$Item.category)
    $itemParent = if ($Item.PSObject.Properties.Name -contains 'parent_category') { Normalize-Token ([string]$Item.parent_category) } else { '' }
    if ($itemCat -eq $cf) { return $true }
    if ($itemParent -and $itemParent -eq $cf) { return $true }
    if ($itemCat.StartsWith("$cf-")) { return $true }
    if ($cf -eq 'card' -and $itemCat.StartsWith('card-')) { return $true }
    if ($cf -eq 'video' -and ($itemCat.StartsWith('video-') -or $itemCat -eq 'subtitle-plate')) { return $true }
    if ($cf -eq 'doc' -and $itemCat.StartsWith('doc-')) { return $true }
    return $false
}

function Match-Game {
    param($Item, [string]$GameFilter)
    if (-not $GameFilter) { return $true }
    if (-not ($Item.PSObject.Properties.Name -contains 'game') -or -not $Item.game) { return $true }
    $gf = Normalize-Token $GameFilter
    foreach ($g in @($Item.game)) {
        if ((Normalize-Token ([string]$g)) -eq $gf) { return $true }
    }
    return $false
}

function Get-ExactMatchInfo {
    param($Item, [string]$QNorm, [string]$QBase, [string]$QNoExt)
    if ($Item.PSObject.Properties.Name -contains 'legacy_duplicate_paths' -and $Item.legacy_duplicate_paths) {
        foreach ($lp in @($Item.legacy_duplicate_paths)) {
            $n = Normalize-Token ([string]$lp)
            if ($n -eq $QNorm) {
                return @{ matched = $true; via_legacy = $true; detail = "legacy duplicate path '$lp' mapped to canonical template" }
            }
        }
    }
    $tokens = New-Object System.Collections.ArrayList
    foreach ($val in @($Item.id, $Item.name, $Item.en_name, $Item.source_path)) {
        if ($val) {
            $n = Normalize-Token ([string]$val)
            [void]$tokens.Add($n)
            $b = [System.IO.Path]::GetFileName($n)
            if ($b) {
                [void]$tokens.Add($b)
                [void]$tokens.Add((Strip-KnownExt $b))
            }
        }
    }
    if ($Item.PSObject.Properties.Name -contains 'aliases' -and $Item.aliases) {
        foreach ($a in @($Item.aliases)) {
            $n = Normalize-Token ([string]$a)
            if ($n) {
                [void]$tokens.Add($n)
                [void]$tokens.Add((Strip-KnownExt $n))
            }
        }
    }
    foreach ($t in $tokens) {
        if ($t -and ($t -eq $QNorm -or $t -eq $QBase -or $t -eq $QNoExt)) {
            return @{ matched = $true; via_legacy = $false; detail = "exact token '$t'" }
        }
    }
    if ($Item.PSObject.Properties.Name -contains 'legacy_duplicate_paths' -and $Item.legacy_duplicate_paths) {
        foreach ($lp in @($Item.legacy_duplicate_paths)) {
            $n = Normalize-Token ([string]$lp)
            $b = [System.IO.Path]::GetFileName($n)
            if ($b -and ($b -eq $QBase -or (Strip-KnownExt $b) -eq $QNoExt)) {
                return @{ matched = $true; via_legacy = $true; detail = "legacy duplicate path '$lp' mapped to canonical template" }
            }
        }
    }
    return @{ matched = $false; via_legacy = $false; detail = '' }
}

function Get-KeywordScore {
    param($Item, [string]$QNorm)
    $score = 0
    $reasons = New-Object System.Collections.Generic.List[string]
    $nameN = Normalize-Token ([string]$Item.name)
    $enN = Normalize-Token ([string]$Item.en_name)
    $idN = Normalize-Token ([string]$Item.id)
    $purposeN = Normalize-Token ([string]$Item.purpose)
    $scopeN = Normalize-Token ([string]$Item.scope)

    if ($idN.Contains($QNorm) -or $nameN.Contains($QNorm) -or ($enN -and $enN.Contains($QNorm))) {
        $score += 60
        $reasons.Add('name/id substring match')
    }
    if ($Item.PSObject.Properties.Name -contains 'aliases' -and $Item.aliases) {
        foreach ($a in @($Item.aliases)) {
            $an = Normalize-Token ([string]$a)
            if ($an -and ($an.Contains($QNorm) -or $QNorm.Contains($an))) {
                $score += 50
                $reasons.Add("alias match '$a'")
                break
            }
        }
    }
    if ($purposeN.Contains($QNorm) -or $scopeN.Contains($QNorm)) {
        $score += 20
        $reasons.Add('purpose/scope keyword match')
    }
    if ($score -gt 0 -and $Item.status -eq 'active') {
        $score += 10
    }
    return @{ score = $score; reason = ($reasons -join '; ') }
}

function Format-Candidate {
    param($Item, [string]$MatchReason, [int]$Score = 0)
    $readiness = Get-AssetReadiness -Item $Item
    return [ordered]@{
        id                   = $Item.id
        name                 = $Item.name
        category             = $Item.category
        asset_role           = $Item.asset_role
        reusable             = [bool]$Item.reusable
        default_for_category = [bool]($Item.PSObject.Properties.Name -contains 'default_for_category' -and $Item.default_for_category)
        asset_ready          = $readiness.asset_ready
        asset_status         = $readiness.asset_status
        read_only            = $readiness.read_only
        preview_ready        = $readiness.preview_ready
        required_assets      = $readiness.required_assets
        missing_assets       = $readiness.missing_assets
        missing_preview      = $readiness.missing_preview
        status               = if ($Item.PSObject.Properties.Name -contains 'status') { $Item.status } else { 'reference' }
        version              = if ($Item.PSObject.Properties.Name -contains 'version') { $Item.version } else { '' }
        purpose              = if ($Item.PSObject.Properties.Name -contains 'purpose') { $Item.purpose } elseif ($Item.PSObject.Properties.Name -contains 'note') { $Item.note } else { '' }
        source_path          = $Item.source_path
        preview_path         = $Item.preview_path
        entrypoint           = if ($Item.PSObject.Properties.Name -contains 'entrypoint') { $Item.entrypoint } else { '' }
        score                = $Score
        match_reason         = $MatchReason
    }
}

$qNorm = Normalize-Token $Query
$qBase = if ($qNorm) { [System.IO.Path]::GetFileName($qNorm) } else { '' }
$qNoExt = if ($qBase) { Strip-KnownExt $qBase } else { '' }

$pool = @($registry.templates | Where-Object { (Match-Category $_ $Category) -and (Match-Game $_ $Game) })
$activePool = @($pool | Where-Object { $_.reusable -eq $true -and $_.status -eq 'active' })
$warnings = New-Object System.Collections.Generic.List[string]

# Case A: Query provided
if ($qNorm) {
    # 1. Exact match among filtered pool (prioritize active, fallback to legacy/standby if explicitly named)
    $exactActive = New-Object System.Collections.ArrayList
    $exactAny = New-Object System.Collections.ArrayList
    foreach ($t in $pool) {
        $em = Get-ExactMatchInfo -Item $t -QNorm $qNorm -QBase $qBase -QNoExt $qNoExt
        if ($em.matched) {
            $cand = Format-Candidate -Item $t -MatchReason $em.detail -Score 100
            $entry = [PSCustomObject]@{ cand = $cand; via_legacy = $em.via_legacy; status = $t.status }
            [void]$exactAny.Add($entry)
            if ($t.status -eq 'active') {
                [void]$exactActive.Add($entry)
            }
        }
    }

    $exactChosen = @(if ($exactActive.Count -gt 0) { $exactActive } else { $exactAny })
    if ($exactChosen.Count -eq 1) {
        $hit = $exactChosen[0]
        if ($hit.via_legacy) {
            $warnings.Add("Query referenced a historical duplicate path in Project output/; automatically resolved to canonical master template: $($hit.cand.source_path). Do NOT edit or treat Project output/ as template source.")
        }
        if ($hit.status -ne 'active') {
            $warnings.Add("Matched template has status '$($hit.status)' (not active default); proceed only because it was explicitly named.")
        }
        Add-ReadinessWarnings -Candidate $hit.cand -Warnings $warnings
        Write-Result -Payload @{
            status               = 'EXACT_MATCH'
            action               = 'USE_TEMPLATE_DIRECTLY'
            reason               = "Exact match on reusable template '$($hit.cand.id)' ($($hit.cand.match_reason)). Reuse directly; do NOT recreate."
            query                = $Query
            category             = $Category
            searched_registry    = 'templates/registry.json'
            searched_directories = $searchedDirs
            selected             = $hit.cand
            candidates           = @($hit.cand)
            warnings             = @($warnings)
        } -ExitCode 0
    }
    elseif ($exactChosen.Count -gt 1) {
        $cands = @($exactChosen | ForEach-Object { $_.cand })
        Write-Result -Payload @{
            status               = 'AMBIGUOUS'
            action               = 'ASK_USER_TO_CHOOSE'
            reason               = "Multiple templates matched '$Query' equally. Present candidates with previews and ask the user to choose."
            query                = $Query
            category             = $Category
            searched_registry    = 'templates/registry.json'
            searched_directories = $searchedDirs
            selected             = $null
            candidates           = $cands
            warnings             = @($warnings)
        } -ExitCode 2
    }

    # 2. Keyword / substring match among active reusable templates
    $scored = New-Object System.Collections.ArrayList
    foreach ($t in $activePool) {
        $ks = Get-KeywordScore -Item $t -QNorm $qNorm
        if ($ks.score -gt 0) {
            [void]$scored.Add((Format-Candidate -Item $t -MatchReason $ks.reason -Score $ks.score))
        }
    }
    $ranked = @($scored.ToArray() | Sort-Object -Property @{ Expression = { $_.score }; Descending = $true }, @{ Expression = { $_.id }; Ascending = $true })

    if ($ranked.Count -eq 1) {
        Add-ReadinessWarnings -Candidate $ranked[0] -Warnings $warnings
        Write-Result -Payload @{
            status               = 'UNIQUE_MATCH'
            action               = 'USE_TEMPLATE_DIRECTLY'
            reason               = "Unique active reusable template matched '$Query' ($($ranked[0].match_reason))."
            query                = $Query
            category             = $Category
            searched_registry    = 'templates/registry.json'
            searched_directories = $searchedDirs
            selected             = $ranked[0]
            candidates           = $ranked
            warnings             = @($warnings)
        } -ExitCode 0
    }
    elseif ($ranked.Count -gt 1) {
        Write-Result -Payload @{
            status               = 'AMBIGUOUS'
            action               = 'ASK_USER_TO_CHOOSE'
            reason               = "Found $($ranked.Count) active reusable templates matching '$Query'. Present candidates and ask the user to choose."
            query                = $Query
            category             = $Category
            searched_registry    = 'templates/registry.json'
            searched_directories = $searchedDirs
            selected             = $null
            candidates           = $ranked
            warnings             = @($warnings)
        } -ExitCode 2
    }

    # 3. Check reference_samples so we explicitly warn instead of silently recreating
    $refMatches = New-Object System.Collections.ArrayList
    foreach ($r in @($registry.reference_samples)) {
        if (-not (Match-Category $r $Category)) { continue }
        $em = Get-ExactMatchInfo -Item $r -QNorm $qNorm -QBase $qBase -QNoExt $qNoExt
        $nameN = Normalize-Token ([string]$r.name)
        $idN = Normalize-Token ([string]$r.id)
        if ($em.matched -or $nameN.Contains($qNorm) -or $idN.Contains($qNorm)) {
            [void]$refMatches.Add((Format-Candidate -Item $r -MatchReason 'reference sample match (reusable=false)' -Score 50))
        }
    }
    if ($refMatches.Count -gt 0) {
        $warnings.Add('Matched item is a reference_sample (reusable=false). Do NOT overwrite or edit it as a template source; confirm with user or select an active reusable template.')
        Write-Result -Payload @{
            status               = 'REFERENCE_ONLY'
            action               = 'DO_NOT_EDIT_REFERENCE_CONFIRM_DERIVE'
            reason               = "Query '$Query' only matched reference sample(s), not an active reusable template."
            query                = $Query
            category             = $Category
            searched_registry    = 'templates/registry.json'
            searched_directories = $searchedDirs
            selected             = $null
            candidates           = @($refMatches.ToArray())
            warnings             = @($warnings)
        } -ExitCode 3
    }

    # 4. Not found
    $fallbackCands = @($activePool | Select-Object -First 8 | ForEach-Object { Format-Candidate -Item $_ -MatchReason 'same-category available template' -Score 0 })
    Write-Result -Payload @{
        status               = 'NOT_FOUND'
        action               = 'ASK_USER_BEFORE_CREATING'
        reason               = "No reusable template matched query '$Query' (category='$Category'). Report searched scope and ask user before creating any new template."
        query                = $Query
        category             = $Category
        searched_registry    = 'templates/registry.json'
        searched_directories = $searchedDirs
        selected             = $null
        candidates           = $fallbackCands
        warnings             = @($warnings)
    } -ExitCode 1
}

# Case B: No query, category filter only (or list all)
if ($activePool.Count -eq 1) {
    $only = Format-Candidate -Item $activePool[0] -MatchReason "unique active template in category '$Category'" -Score 100
    Add-ReadinessWarnings -Candidate $only -Warnings $warnings
    Write-Result -Payload @{
        status               = 'UNIQUE_MATCH'
        action               = 'USE_TEMPLATE_DIRECTLY'
        reason               = "Exactly one active reusable template exists for category '$Category'."
        query                = $Query
        category             = $Category
        searched_registry    = 'templates/registry.json'
        searched_directories = $searchedDirs
        selected             = $only
        candidates           = @($only)
        warnings             = @($warnings)
    } -ExitCode 0
}
elseif ($activePool.Count -gt 1) {
    $cands = New-Object System.Collections.ArrayList
    foreach ($t in $activePool) {
        [void]$cands.Add((Format-Candidate -Item $t -MatchReason "active template in category '$Category'" -Score 50))
    }
    if ($IncludeReference) {
        foreach ($r in @($registry.reference_samples | Where-Object { Match-Category $_ $Category })) {
            [void]$cands.Add((Format-Candidate -Item $r -MatchReason 'reference sample (non-reusable)' -Score 0))
        }
    }
    Write-Result -Payload @{
        status               = 'AMBIGUOUS'
        action               = 'ASK_USER_TO_CHOOSE'
        reason               = "Found $($activePool.Count) active reusable templates in category '$Category'. Ask the user to choose rather than guessing."
        query                = $Query
        category             = $Category
        searched_registry    = 'templates/registry.json'
        searched_directories = $searchedDirs
        selected             = $null
        candidates           = @($cands.ToArray())
        warnings             = @($warnings)
    } -ExitCode 2
}
else {
    Write-Result -Payload @{
        status               = 'NOT_FOUND'
        action               = 'ASK_USER_BEFORE_CREATING'
        reason               = "No active reusable template found for category '$Category' (game='$Game'). Ask user before creating."
        query                = $Query
        category             = $Category
        searched_registry    = 'templates/registry.json'
        searched_directories = $searchedDirs
        selected             = $null
        candidates           = @()
        warnings             = @($warnings)
    } -ExitCode 1
}
