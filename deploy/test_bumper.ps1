<#
.SYNOPSIS
    Standalone PowerShell test suite for personal-bumper/render.ps1 and tools/resolve-template.ps1.
.DESCRIPTION
    Runs isolated tests inside a temporary directory without requiring real media files
    or a bundled ffmpeg binary, and cleans up all temporary files on completion.
#>
$ErrorActionPreference = 'Stop'

$frameworkRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$renderScript = Join-Path $frameworkRoot 'templates\video\personal-bumper\render.ps1'
$resolveScript = Join-Path $frameworkRoot 'tools\resolve-template.ps1'
$registryFile = Join-Path $frameworkRoot 'templates\registry.json'

$passed = 0
$failed = New-Object System.Collections.Generic.List[string]

function Assert-True {
    param(
        [bool]$Condition,
        [Parameter(Mandatory)][string]$Message
    )
    if (-not $Condition) {
        throw "Assertion failed: $Message"
    }
}

function Assert-Equal {
    param(
        $Expected,
        $Actual,
        [Parameter(Mandatory)][string]$Message
    )
    if ($Expected -ne $Actual) {
        throw "Assertion failed: $Message (expected '$Expected', actual '$Actual')"
    }
}

function Assert-Contains {
    param(
        [object[]]$Collection,
        [string]$Item,
        [Parameter(Mandatory)][string]$Message
    )
    $found = $false
    foreach ($entry in @($Collection)) {
        if ([string]$entry -eq $Item) {
            $found = $true
            break
        }
    }
    if (-not $found) {
        $joined = (@($Collection) -join ', ')
        throw "Assertion failed: $Message (missing '$Item' in [$joined])"
    }
}

function Assert-NotContains {
    param(
        [object[]]$Collection,
        [string]$Item,
        [Parameter(Mandatory)][string]$Message
    )
    foreach ($entry in @($Collection)) {
        if ([string]$entry -eq $Item) {
            throw "Assertion failed: $Message (unexpectedly found '$Item')"
        }
    }
}

function New-PlaceholderFile {
    param(
        [Parameter(Mandatory)][string]$Path,
        [string]$Content = 'placeholder'
    )
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding $false
    [IO.File]::WriteAllText($Path, $Content, $utf8NoBom)
}

function Invoke-Resolver {
    param([hashtable]$Parameters)
    $global:LASTEXITCODE = 0
    $rawLines = & $resolveScript @Parameters
    $code = $LASTEXITCODE
    $text = (@($rawLines) -join "`n").Trim()
    $data = if ($text) { $text | ConvertFrom-Json } else { $null }
    return [pscustomobject]@{
        ExitCode = $code
        Raw      = $text
        Data     = $data
    }
}

function Invoke-TestCase {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][scriptblock]$Body
    )
    try {
        & $Body
        $script:passed++
        Write-Host ("[PASS] {0}" -f $Name)
    }
    catch {
        $script:failed.Add(("{0}: {1}" -f $Name, $_.Exception.Message))
        Write-Host ("[FAIL] {0}: {1}" -f $Name, $_.Exception.Message)
    }
}

$tempRoot = Join-Path ([IO.Path]::GetTempPath()) ('test-bumper-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null

# Create a mock ffmpeg PowerShell script (no external binary or media required)
$mockFfmpeg = Join-Path $tempRoot 'mock-ffmpeg.ps1'
$mockLog = Join-Path $tempRoot 'mock-ffmpeg-log.jsonl'
$mockSource = @'
$ErrorActionPreference = 'Stop'
$logPath = $env:MOCK_FFMPEG_LOG
$inputs = New-Object System.Collections.Generic.List[string]
$filterComplex = ''
for ($i = 0; $i -lt $args.Count; $i++) {
    if ($args[$i] -eq '-i' -and ($i + 1) -lt $args.Count) {
        $inputs.Add([string]$args[$i + 1])
    }
    elseif ($args[$i] -eq '-filter_complex' -and ($i + 1) -lt $args.Count) {
        $filterComplex = [string]$args[$i + 1]
    }
}
$outputFile = [string]$args[$args.Count - 1]
$cwd = (Get-Location).Path
$titleText = $null
$titleHasBom = $false
$titleFile = Join-Path $cwd 'title.txt'
if (Test-Path -LiteralPath $titleFile -PathType Leaf) {
    $bytes = [IO.File]::ReadAllBytes($titleFile)
    if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
        $titleHasBom = $true
    }
    $titleText = [System.Text.Encoding]::UTF8.GetString($bytes)
}
$avatarExists = $null
foreach ($inp in $inputs) {
    if ($inp -notlike 'color=*' -and $inp -notlike 'anullsrc=*' -and $inp -notlike 'anoisesrc=*') {
        $avatarExists = (Test-Path -LiteralPath $inp -PathType Leaf)
    }
}
$parent = Split-Path -Parent $outputFile
if ($parent -and -not (Test-Path -LiteralPath $parent)) {
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
}
[IO.File]::WriteAllText($outputFile, "mock-output:$outputFile")
if ($logPath) {
    $record = [ordered]@{
        cwd            = $cwd
        inputs         = [string[]]$inputs.ToArray()
        filter_complex = $filterComplex
        output         = $outputFile
        title_text     = $titleText
        title_has_bom  = $titleHasBom
        input_exists   = $avatarExists
    } | ConvertTo-Json -Compress -Depth 5
    [IO.File]::AppendAllText($logPath, $record + "`n", (New-Object System.Text.UTF8Encoding $false))
}
exit 0
'@
New-PlaceholderFile -Path $mockFfmpeg -Content $mockSource

$prevMockLog = $env:MOCK_FFMPEG_LOG
$env:MOCK_FFMPEG_LOG = $mockLog

try {
    Invoke-TestCase 'render.ps1 parses cleanly without duplicate parameters' {
        $tokens = $null
        $parseErrors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($renderScript, [ref]$tokens, [ref]$parseErrors)
        Assert-Equal 0 $parseErrors.Count 'render.ps1 should have zero syntax/parse errors'
        Assert-True ($null -ne $ast.ParamBlock) 'render.ps1 should define a param block'
        $paramNames = @($ast.ParamBlock.Parameters | ForEach-Object { $_.Name.VariablePath.UserPath })
        $uniqueNames = @($paramNames | Sort-Object -Unique)
        Assert-Equal $uniqueNames.Count $paramNames.Count 'render.ps1 must not declare duplicate parameters'
        Assert-Contains $paramNames 'AvatarPath' 'AvatarPath parameter must exist'
        Assert-Contains $paramNames 'DisplayName' 'DisplayName parameter must exist'
        Assert-Contains $paramNames 'OutputDirectory' 'OutputDirectory parameter must exist'
    }

    Invoke-TestCase 'resolve-template.ps1 parses cleanly' {
        $tokens = $null
        $parseErrors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile($resolveScript, [ref]$tokens, [ref]$parseErrors)
        Assert-Equal 0 $parseErrors.Count 'resolve-template.ps1 should have zero syntax/parse errors'
    }

    Invoke-TestCase 'render.ps1 handles relative paths, preserves existing title-text.tmp, and keeps primary font design' {
        if (Test-Path -LiteralPath $mockLog) { Remove-Item -LiteralPath $mockLog -Force }
        $caseDir = Join-Path $tempRoot 'case-relative'
        $workDir = Join-Path $caseDir 'work'
        $outDir = Join-Path $caseDir 'out'
        $fontDir = Join-Path $caseDir 'fonts-primary'
        New-PlaceholderFile -Path (Join-Path $workDir 'rel-avatar.png') -Content 'fake-png'
        New-PlaceholderFile -Path (Join-Path $outDir 'title-text.tmp') -Content 'DO-NOT-OVERWRITE'
        New-PlaceholderFile -Path (Join-Path $fontDir 'Gabriola.ttf') -Content 'fake-font'
        New-PlaceholderFile -Path (Join-Path $fontDir 'seguisym.ttf') -Content 'fake-font'

        Push-Location -LiteralPath $workDir
        try {
            $warnings = @(& $renderScript -AvatarPath '.\rel-avatar.png' -DisplayName 'TestCreator' -OutputDirectory '..\out' -FfmpegPath $mockFfmpeg -FontDirectories @($fontDir) 3>&1 | Where-Object { $_ -is [System.Management.Automation.WarningRecord] })
        }
        finally {
            Pop-Location
        }

        Assert-Equal 0 $warnings.Count 'Primary fonts present should not emit fallback warnings'
        Assert-True (Test-Path -LiteralPath (Join-Path $outDir 'title-card.png') -PathType Leaf) 'title-card.png should be generated'
        Assert-True (Test-Path -LiteralPath (Join-Path $outDir 'intro.mp4') -PathType Leaf) 'intro.mp4 should be generated'
        Assert-True (Test-Path -LiteralPath (Join-Path $outDir 'outro.mp4') -PathType Leaf) 'outro.mp4 should be generated'

        $preserved = [IO.File]::ReadAllText((Join-Path $outDir 'title-text.tmp'))
        Assert-Equal 'DO-NOT-OVERWRITE' $preserved 'Pre-existing title-text.tmp in OutputDirectory must not be overwritten or deleted'

        $calls = @([IO.File]::ReadAllLines($mockLog) | ForEach-Object { $_ | ConvertFrom-Json })
        Assert-Equal 3 $calls.Count 'render.ps1 should invoke ffmpeg 3 times (title, intro, outro)'
        Assert-True ([bool]$calls[0].input_exists) 'Resolved relative avatar path must exist when ffmpeg runs'
        Assert-Equal 'TestCreator' $calls[0].title_text 'Title text file should contain DisplayName'
        Assert-True (-not [bool]$calls[0].title_has_bom) 'Title text file should be UTF-8 without BOM'
        Assert-True ($calls[0].cwd -ne $outDir) 'Title temp file must be isolated outside OutputDirectory'
        Assert-True (-not (Test-Path -LiteralPath $calls[0].cwd)) 'Temporary working directory must be cleaned up after rendering'
        Assert-True ($calls[0].filter_complex -like '*Gabriola.ttf*') 'Primary title font Gabriola.ttf should be used when available'
        Assert-True ($calls[0].filter_complex -like '*seguisym.ttf*') 'Primary symbol font seguisym.ttf should be used when available'
        Assert-True ($calls[0].filter_complex.Contains([string][char]0x25C6)) 'Diamond ornament glyph should be preserved'
    }

    Invoke-TestCase 'render.ps1 falls back cleanly when Gabriola.ttf and seguisym.ttf are missing' {
        if (Test-Path -LiteralPath $mockLog) { Remove-Item -LiteralPath $mockLog -Force }
        $caseDir = Join-Path $tempRoot 'case-fallback-fonts'
        $outDir = Join-Path $caseDir 'out'
        $fontDir = Join-Path $caseDir 'fonts-fallback'
        $avatar = Join-Path $caseDir 'avatar.png'
        New-PlaceholderFile -Path $avatar -Content 'fake-png'
        New-PlaceholderFile -Path (Join-Path $fontDir 'arial.ttf') -Content 'fake-font'

        $warnings = @(& $renderScript -AvatarPath $avatar -DisplayName 'FallbackUser' -OutputDirectory $outDir -FfmpegPath $mockFfmpeg -FontDirectories @($fontDir) 3>&1 | Where-Object { $_ -is [System.Management.Automation.WarningRecord] })

        Assert-True ($warnings.Count -ge 2) 'Missing Gabriola.ttf and seguisym.ttf should emit fallback warnings'
        $calls = @([IO.File]::ReadAllLines($mockLog) | ForEach-Object { $_ | ConvertFrom-Json })
        Assert-Equal 3 $calls.Count 'Fallback font render should complete all 3 ffmpeg stages'
        Assert-True ($calls[0].filter_complex -like '*arial.ttf*') 'Fallback font arial.ttf should be used in filter_complex'
        Assert-True ($calls[0].filter_complex -notlike '*Gabriola.ttf*') 'Missing Gabriola.ttf must not be passed to ffmpeg'
        Assert-True ($calls[0].filter_complex -notlike '*seguisym.ttf*') 'Missing seguisym.ttf must not be passed to ffmpeg'
    }

    Invoke-TestCase 'render.ps1 uses geometric accent fallback when no symbol font exists' {
        if (Test-Path -LiteralPath $mockLog) { Remove-Item -LiteralPath $mockLog -Force }
        $caseDir = Join-Path $tempRoot 'case-custom-font-only'
        $outDir = Join-Path $caseDir 'out'
        $fontDir = Join-Path $caseDir 'fonts-custom'
        $avatar = Join-Path $caseDir 'avatar.png'
        New-PlaceholderFile -Path $avatar -Content 'fake-png'
        New-PlaceholderFile -Path (Join-Path $fontDir 'custom-display.ttf') -Content 'fake-font'

        $warnings = @(& $renderScript -AvatarPath $avatar -DisplayName 'CustomFontUser' -OutputDirectory $outDir -FfmpegPath $mockFfmpeg -FontDirectories @($fontDir) 3>&1 | Where-Object { $_ -is [System.Management.Automation.WarningRecord] })

        Assert-True ($warnings.Count -ge 2) 'Missing primary title and symbol fonts should emit warnings'
        $calls = @([IO.File]::ReadAllLines($mockLog) | ForEach-Object { $_ | ConvertFrom-Json })
        Assert-Equal 3 $calls.Count 'Render should succeed using custom title font and geometric accents'
        Assert-True ($calls[0].filter_complex -like '*custom-display.ttf*') 'Any available font should be selected as title fallback'
        Assert-True ($calls[0].filter_complex -like '*drawbox=x=744:y=723:w=8:h=8:color=0x8C7158:t=fill*') 'Geometric accent drawbox should replace missing symbol font'
    }

    Invoke-TestCase 'render.ps1 fails fast with clear error when no fonts exist at all' {
        $caseDir = Join-Path $tempRoot 'case-no-fonts'
        $outDir = Join-Path $caseDir 'out'
        $emptyFonts = Join-Path $caseDir 'empty-fonts'
        $avatar = Join-Path $caseDir 'avatar.png'
        New-Item -ItemType Directory -Force -Path $emptyFonts | Out-Null
        New-PlaceholderFile -Path $avatar -Content 'fake-png'

        $threw = $false
        $errMsg = ''
        try {
            $null = & $renderScript -AvatarPath $avatar -DisplayName 'NoFont' -OutputDirectory $outDir -FfmpegPath $mockFfmpeg -FontDirectories @($emptyFonts) 3>&1
        }
        catch {
            $threw = $true
            $errMsg = $_.Exception.Message
        }
        Assert-True $threw 'render.ps1 must fail cleanly when no title font is available'
        Assert-True ($errMsg -like '*No usable title font found*') "Expected clear missing-font message, got: $errMsg"
    }

    Invoke-TestCase 'render.ps1 fails fast when AvatarPath does not exist' {
        $caseDir = Join-Path $tempRoot 'case-missing-avatar'
        $outDir = Join-Path $caseDir 'out'
        $threw = $false
        $errMsg = ''
        try {
            & $renderScript -AvatarPath (Join-Path $caseDir 'missing.png') -OutputDirectory $outDir -FfmpegPath $mockFfmpeg
        }
        catch {
            $threw = $true
            $errMsg = $_.Exception.Message
        }
        Assert-True $threw 'render.ps1 must throw when AvatarPath is missing'
        Assert-True ($errMsg -like '*Avatar file not found*') "Expected missing-avatar error, got: $errMsg"
    }

    Invoke-TestCase 'resolve-template.ps1 live framework registry validates and reports bumper readiness accurately' {
        $val = Invoke-Resolver -Parameters @{ ValidateRegistry = $true; Json = $true }
        Assert-Equal 0 $val.ExitCode 'Live ValidateRegistry without -RequireAssets should exit 0'
        Assert-Equal 'VALIDATE_OK' $val.Data.status 'Live registry should validate cleanly'

        # Verify dependencies regardless of whether the user has imported media.
        foreach ($key in 'standard-bumper','personal-bumper') {
            $result = Invoke-Resolver -Parameters @{ Query = $key; Json = $true }
            Assert-Equal 'EXACT_MATCH' $result.Data.status 'bumper lookup'
            $ready = (Test-Path "$frameworkRoot/templates/video/$key/intro.mp4" -PathType Leaf) -and (Test-Path "$frameworkRoot/templates/video/$key/outro.mp4" -PathType Leaf)
            Assert-Equal $ready ([bool]$result.Data.selected.asset_ready) 'bumper availability'
        }
    }

    Invoke-TestCase 'resolve-template.ps1 distinguishes standard-bumper outro_path and preview_path' {
        $ws = Join-Path $tempRoot 'ws-standard-bumper'
        New-Item -ItemType Directory -Force -Path (Join-Path $ws 'templates') | Out-Null
        Copy-Item -LiteralPath $registryFile -Destination (Join-Path $ws 'templates\registry.json')

        # 1. Only intro.mp4 present -> outro.mp4 missing -> NOT ready
        New-PlaceholderFile -Path (Join-Path $ws 'templates\video\standard-bumper\intro.mp4')
        $r1 = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'standard-bumper'; Json = $true }
        Assert-Equal 0 $r1.ExitCode 'standard-bumper query should keep exit code 0'
        Assert-Equal $false ([bool]$r1.Data.selected.asset_ready) 'Missing outro.mp4 must set asset_ready=false'
        Assert-Equal 'missing_assets' $r1.Data.selected.asset_status 'Missing outro.mp4 must report missing_assets'
        Assert-Contains $r1.Data.selected.missing_assets 'templates/video/standard-bumper/outro.mp4' 'outro.mp4 must appear in missing_assets'
        Assert-NotContains $r1.Data.selected.missing_assets 'templates/video/standard-bumper/intro.mp4' 'intro.mp4 exists and must not appear in missing_assets'

        # 2. Both intro.mp4 and outro.mp4 present, preview missing -> asset_ready=true, preview_ready=false
        New-PlaceholderFile -Path (Join-Path $ws 'templates\video\standard-bumper\outro.mp4')
        $r2 = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'standard-bumper'; Json = $true }
        Assert-Equal $true ([bool]$r2.Data.selected.asset_ready) 'Both intro and outro present should set asset_ready=true even without preview'
        Assert-Equal $false ([bool]$r2.Data.selected.preview_ready) 'Missing intro-preview.png should set preview_ready=false'
        Assert-Equal 'ready_without_preview' $r2.Data.selected.asset_status 'Missing preview should report ready_without_preview'
        Assert-Equal 'templates/video/standard-bumper/intro-preview.png' $r2.Data.selected.missing_preview 'missing_preview should identify intro-preview.png'

        # 3. Preview also present -> asset_ready=true, preview_ready=true, asset_status=ready
        New-PlaceholderFile -Path (Join-Path $ws 'templates\video\standard-bumper\intro-preview.png')
        $r3 = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'standard-bumper'; Json = $true }
        Assert-Equal $true ([bool]$r3.Data.selected.asset_ready) 'All standard-bumper files present should be asset_ready=true'
        Assert-Equal $true ([bool]$r3.Data.selected.preview_ready) 'Preview present should set preview_ready=true'
        Assert-Equal 'ready' $r3.Data.selected.asset_status 'All files present should report asset_status=ready'
        Assert-Equal '' $r3.Data.selected.missing_preview 'missing_preview should be empty when preview exists'
    }

    Invoke-TestCase 'resolve-template.ps1 checks personal-bumper splicing dependencies (intro, outro, timeline.ps1)' {
        $ws = Join-Path $tempRoot 'ws-personal-bumper'
        New-Item -ItemType Directory -Force -Path (Join-Path $ws 'templates') | Out-Null
        Copy-Item -LiteralPath $registryFile -Destination (Join-Path $ws 'templates\registry.json')

        # 1. Only assemble.ps1 exists -> missing intro.mp4, outro.mp4, timeline.ps1
        New-PlaceholderFile -Path (Join-Path $ws 'templates\video\personal-bumper\assemble.ps1')
        $r1 = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'personal-bumper'; Json = $true }
        Assert-Equal $false ([bool]$r1.Data.selected.asset_ready) 'assemble.ps1 alone must not be asset_ready'
        Assert-Contains $r1.Data.selected.missing_assets 'templates/video/personal-bumper/intro.mp4' 'Should require personal-bumper intro.mp4'
        Assert-Contains $r1.Data.selected.missing_assets 'templates/video/personal-bumper/outro.mp4' 'Should require personal-bumper outro.mp4'
        Assert-Contains $r1.Data.selected.missing_assets 'tools/video-tools/timeline.ps1' 'Should require shared timeline.ps1'

        # 2. Add intro.mp4 and outro.mp4 without timeline.ps1 -> still missing timeline.ps1
        New-PlaceholderFile -Path (Join-Path $ws 'templates\video\personal-bumper\intro.mp4')
        New-PlaceholderFile -Path (Join-Path $ws 'templates\video\personal-bumper\outro.mp4')
        $r2 = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'personal-bumper'; Json = $true }
        Assert-Equal $false ([bool]$r2.Data.selected.asset_ready) 'Missing timeline.ps1 must keep asset_ready=false'
        Assert-Equal 1 @($r2.Data.selected.missing_assets).Count 'Only timeline.ps1 should remain missing'
        Assert-Contains $r2.Data.selected.missing_assets 'tools/video-tools/timeline.ps1' 'Missing asset should be timeline.ps1'

        # 3. Add timeline.ps1 without title-card.png -> ready_without_preview
        New-PlaceholderFile -Path (Join-Path $ws 'tools\video-tools\timeline.ps1')
        $r3 = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'personal-bumper'; Json = $true }
        Assert-Equal $true ([bool]$r3.Data.selected.asset_ready) 'All splicing deps present should set asset_ready=true'
        Assert-Equal $false ([bool]$r3.Data.selected.preview_ready) 'Missing title-card.png should set preview_ready=false'
        Assert-Equal 'ready_without_preview' $r3.Data.selected.asset_status 'Should report ready_without_preview'

        # 4. Add title-card.png -> ready
        New-PlaceholderFile -Path (Join-Path $ws 'templates\video\personal-bumper\title-card.png')
        $r4 = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'personal-bumper'; Json = $true }
        Assert-Equal $true ([bool]$r4.Data.selected.asset_ready) 'Full personal-bumper deps + preview should be asset_ready=true'
        Assert-Equal $true ([bool]$r4.Data.selected.preview_ready) 'Preview present should set preview_ready=true'
        Assert-Equal 'ready' $r4.Data.selected.asset_status 'Full personal-bumper should report ready'
    }

    Invoke-TestCase 'resolve-template.ps1 treats archived reference samples as read-only even when files exist' {
        $ws = Join-Path $tempRoot 'ws-archive-readonly'
        New-Item -ItemType Directory -Force -Path (Join-Path $ws 'templates') | Out-Null
        Copy-Item -LiteralPath $registryFile -Destination (Join-Path $ws 'templates\registry.json')

        # 1. Missing archive file -> REFERENCE_ONLY exit 3, asset_ready=false, reference_missing
        $r1 = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'archive/card-shield-wall-v3'; Json = $true }
        Assert-Equal 3 $r1.ExitCode 'Reference sample query must keep exit code 3'
        Assert-Equal 'REFERENCE_ONLY' $r1.Data.status 'Status must be REFERENCE_ONLY'
        Assert-Equal $true ([bool]$r1.Data.candidates[0].read_only) 'Archive sample must be flagged read_only=true'
        Assert-Equal $false ([bool]$r1.Data.candidates[0].asset_ready) 'Missing archive sample must have asset_ready=false'
        Assert-Equal 'reference_missing' $r1.Data.candidates[0].asset_status 'Missing archive sample should report reference_missing'

        # 2. Existing archive file + preview -> STILL read-only (asset_ready=false, asset_status=reference_only)
        $srcRel = [string]$r1.Data.candidates[0].source_path
        $prevRel = [string]$r1.Data.candidates[0].preview_path
        New-PlaceholderFile -Path (Join-Path $ws ($srcRel.Replace('/', '\')))
        New-PlaceholderFile -Path (Join-Path $ws ($prevRel.Replace('/', '\')))

        $r2 = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'archive/card-shield-wall-v3'; Json = $true }
        Assert-Equal 3 $r2.ExitCode 'Existing archive sample must still exit 3'
        Assert-Equal 'REFERENCE_ONLY' $r2.Data.status 'Existing archive sample must remain REFERENCE_ONLY'
        Assert-Equal $true ([bool]$r2.Data.candidates[0].read_only) 'Existing archive sample must remain read_only=true'
        Assert-Equal $false ([bool]$r2.Data.candidates[0].asset_ready) 'Read-only archive must NEVER report asset_ready=true'
        Assert-Equal 'reference_only' $r2.Data.candidates[0].asset_status 'Existing archive sample should report reference_only'
        Assert-Equal $true ([bool]$r2.Data.candidates[0].preview_ready) 'Existing archive preview should report preview_ready=true'
        Assert-Equal 0 @($r2.Data.candidates[0].missing_assets).Count 'Existing archive should have no missing_assets'
    }

    Invoke-TestCase 'resolve-template.ps1 treats missing preview on active code template as ready_without_preview' {
        $ws = Join-Path $tempRoot 'ws-preview-missing'
        New-Item -ItemType Directory -Force -Path (Join-Path $ws 'templates') | Out-Null
        Copy-Item -LiteralPath $registryFile -Destination (Join-Path $ws 'templates\registry.json')

        New-PlaceholderFile -Path (Join-Path $ws 'tools\card-renderer\templates\index.mjs') -Content 'export default {};'
        $r = Invoke-Resolver -Parameters @{ WorkspaceRoot = $ws; Query = 'gear-large'; Json = $true }
        Assert-Equal 0 $r.ExitCode 'gear-large exact match should exit 0'
        Assert-Equal 'EXACT_MATCH' $r.Data.status 'gear-large should match exactly'
        Assert-Equal $true ([bool]$r.Data.selected.asset_ready) 'Code template with source_path present must be asset_ready=true without preview'
        Assert-Equal $false ([bool]$r.Data.selected.preview_ready) 'Missing preview PNG must report preview_ready=false'
        Assert-Equal 'ready_without_preview' $r.Data.selected.asset_status 'Should distinguish ready_without_preview'
        Assert-Equal 'templates/card/card-renderer-previews/gear-large.png' $r.Data.selected.missing_preview 'Should report exact missing preview path'
        Assert-True (@($r.Data.warnings).Count -ge 1) 'Should include a non-blocking warning about missing preview'
    }
}
finally {
    $env:MOCK_FFMPEG_LOG = $prevMockLog
    if (Test-Path -LiteralPath $tempRoot) {
        Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host ("Summary: {0} passed, {1} failed" -f $passed, $failed.Count)
if ($failed.Count -gt 0) {
    exit 1
}
exit 0
