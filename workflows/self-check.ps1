#Requires -Version 5.1

[CmdletBinding()]
param(
    [ValidateSet('All', 'Video', 'Documents', 'Knowledge', 'Tools')]
    [string]$Scope = 'All',
    [ValidateNotNullOrEmpty()]
    [string]$ReportPath
)

$ErrorActionPreference = 'Stop'
$priorPython = @{}
foreach ($key in 'PYTHONPATH','PYTHONHOME','PYTHONSTARTUP','PYTHONUSERBASE','PYTHONDONTWRITEBYTECODE') {
    $priorPython[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}
$workspace = Split-Path -Parent $PSScriptRoot
$projectSkills = Join-Path $workspace '.agents/skills'
$registeredChecks = @{}
$checks = [Collections.Generic.List[object]]::new()
$utf8 = [Text.UTF8Encoding]::new($false)

function Invoke-Check {
    param(
        [string]$Area, [string]$Name, [scriptblock]$Run,
        [string]$Dependency, [string]$DependencyName
    )

    $registeredChecks[$Name] = @($registeredChecks[$Name] | Where-Object { $_ }) + @($Area)
    if ($Scope -ne 'All' -and $Scope -ne $Area) { return }

    $status = 'PASS'
    if ($DependencyName -and -not $Dependency) {
        $status = 'SKIP'
        $evidence = "Missing dependency: $DependencyName"
    } else {
        try {
            $evidence = (& $Run) -join ' '
        } catch {
            $status = 'FAIL'
            $evidence = $_.Exception.Message
        }
    }

    $checks.Add([pscustomobject][ordered]@{
        scope = $Area
        check = $Name
        status = $status
        evidence = $evidence
    })
    Write-Host "[$status] $Area / $Name - $evidence"
}

function Invoke-LocalCommand([string]$Executable, [string[]]$Arguments, [int]$ExpectedExitCode = 0) {
    $effectiveArgs = @($Arguments)
    if ([IO.Path]::GetFileName($Executable) -imatch '^pythonw?(\d+(\.\d+)*)?(\.exe)?$') {
        $effectiveArgs = @('-E', '-s') + $effectiveArgs
    }
    $originalEncoding = [Console]::OutputEncoding
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        [Console]::OutputEncoding = $utf8
        $output = & $Executable @effectiveArgs 2>&1
        $exitCode = $LASTEXITCODE
    } finally {
        [Console]::OutputEncoding = $originalEncoding
    }

    $message = ($output | ForEach-Object { [string]$_ }) -join "`n"
    if ($exitCode -ne $ExpectedExitCode) {
        $excerpt = ($message -split '\r?\n' | Where-Object { $_ } | Select-Object -First 10) -join ' / '
        throw "Expected exit $ExpectedExitCode, got ${exitCode}. $excerpt"
    }
    $message.Trim()
}

function Get-LocalFile([string]$Path) {
    if (Test-Path -LiteralPath $Path -PathType Leaf) { (Resolve-Path -LiteralPath $Path).Path }
}

function Get-RequiredFile([string]$Path) {
    $file = Get-LocalFile $Path
    if (-not $file) { throw "Missing input file: $Path" }
    $file
}

function Read-Json([string]$Path) {
    Get-Content -LiteralPath (Get-RequiredFile $Path) -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Test-PowerShellSyntax([string[]]$Paths) {
    $problems = foreach ($path in $Paths) {
        $file = Get-LocalFile $path
        if (-not $file) {
            "Missing script: $path"
            continue
        }
        $errors = $null
        $null = [System.Management.Automation.Language.Parser]::ParseFile($file, [ref]$null, [ref]$errors)
        foreach ($parseError in $errors) {
            "${path}:$($parseError.Extent.StartLineNumber) $($parseError.Message)"
        }
    }
    if ($problems) { throw ($problems -join ' / ') }
    $Paths -join ', '
}

function Invoke-WithTemporaryDirectory([scriptblock]$Run, [string]$BasePath = [IO.Path]::GetTempPath()) {
    $root = (Resolve-Path -LiteralPath $BasePath).Path.TrimEnd('\', '/')
    $prefix = Join-Path $root 'gpt-workflow-check-'
    $folder = "$prefix$([guid]::NewGuid().ToString('N'))"
    $null = [IO.Directory]::CreateDirectory($folder)
    try {
        & $Run $folder
    } finally {
        $resolved = (Resolve-Path -LiteralPath $folder).Path
        $directory = Get-Item -LiteralPath $resolved -Force
        if ($resolved -ne $folder -or -not $resolved.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -or
            $directory.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
            throw "Unsafe temporary directory cleanup path: $resolved"
        }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}

function Write-FixtureJson([string]$Path, $Value) {
    [IO.File]::WriteAllText($Path, (ConvertTo-Json -InputObject $Value -Depth 8 -Compress), $utf8)
}

Push-Location -LiteralPath $workspace
try {
    foreach ($key in $priorPython.Keys) { [Environment]::SetEnvironmentVariable($key, $null, 'Process') }
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $python = Get-LocalFile 'tools/poe-kit/servers/Scripts/python.exe'
    $node = Get-LocalFile 'tools/runtime/node/node.exe'

    Invoke-Check Video 'PowerShell syntax' {
        Test-PowerShellSyntax @(
            'tools/video-tools/timeline.ps1',
            'tools/video-tools/assemble-cuts.ps1',
            'tools/video-tools/whisper.ps1',
            'templates/video/personal-bumper/assemble.ps1'
        )
    }
    Invoke-Check Video 'Motion demo plan' {
        $motionRoot = Join-Path $projectSkills 'poe-build-motion'
        $script = Get-RequiredFile (Join-Path $motionRoot 'scripts/prepare.mjs')
        $plan = Get-RequiredFile (Join-Path $motionRoot 'assets/demo/plan.json')
        $null = Invoke-LocalCommand $node @($script, 'check', $plan)
        $demo = Read-Json $plan
        if ($demo.shots.Count -eq 0) { throw 'The demo plan has no shots.' }

        Invoke-WithTemporaryDirectory {
            param($folder)
            $fixture = Join-Path $folder 'plan.json'
            $shots = foreach ($index in 0..2) {
                @{
                    id = "shot-$index"; type = 'mechanic'; start = $index; end = 3
                    title = 'Fixture'; lines = @(@{ text = 'Cue'; at = $index })
                }
            }
            Write-FixtureJson $fixture @{ duration = 3; shots = @($shots[0], $shots[1]) }
            $null = Invoke-LocalCommand $node @($script, 'check', $fixture)
            Write-FixtureJson $fixture @{ duration = 3; shots = $shots }
            $rejection = Invoke-LocalCommand $node @($script, 'check', $fixture) 1
            if ($rejection -notmatch 'shot-2.*最多显示两张卡片') {
                throw 'The three-shot overlap was rejected for an unexpected reason.'
            }
        }
        "Demo has $($demo.shots.Count) shots over $($demo.duration) s; timing and local images validated. Two overlapping shots accepted and three rejected."
    } $node 'project Node.js'
    Invoke-Check Video 'Irongrasp affix rule validation (CARD-01)' {
        $irongrasp = Get-RequiredFile 'tools/video-tools/irongrasp-demo.mjs'
        Invoke-WithTemporaryDirectory {
            param($folder)
            $validFile = Join-Path $folder 'valid-single-desecrated.json'
            $invalidFile = Join-Path $folder 'invalid-dual-desecrated.json'
            $baseItem = @{
                base = '單挑法杖'; englishName = 'Dueling Wand'; rarity = 'rare'
                runeSprites = @{ prefixes = 'prefix.webp'; suffixes = 'suffix.webp' }
                affixes = @{
                    prefixes = @(@{ state = 'mod'; text = '增加 100% 法術傷害' }, @{ state = 'unrevealed' }, @{ state = 'empty' })
                    suffixes = @(@{ state = 'mod'; text = '+3 所有法術技能等級' }, @{ state = 'any' }, @{ state = 'empty' })
                }
            }
            Write-FixtureJson $validFile $baseItem
            $okOut = Invoke-LocalCommand $node @($irongrasp, '--check-only', '--item', $validFile)
            $okObj = $okOut | ConvertFrom-Json
            if (-not $okObj.ok -or $okObj.desecratedCount -ne 1) {
                throw "Expected valid single-desecrated fixture to pass with desecratedCount=1, got: $okOut"
            }
            $dualItem = @{
                base = '單挑法杖'; englishName = 'Dueling Wand'; rarity = 'rare'
                runeSprites = @{ prefixes = 'prefix.webp'; suffixes = 'suffix.webp' }
                affixes = @{
                    prefixes = @(@{ state = 'revealed'; text = '增加 80% 元素傷害' }, @{ state = 'empty' }, @{ state = 'empty' })
                    suffixes = @(@{ state = 'unrevealed' }, @{ state = 'empty' }, @{ state = 'empty' })
                }
            }
            Write-FixtureJson $invalidFile $dualItem
            $rejOut = Invoke-LocalCommand $node @($irongrasp, '--check-only', '--item', $invalidFile) 1
            if ($rejOut -notmatch 'at most 1 desecrated affix') {
                throw "Dual-desecrated fixture was rejected for unexpected reason: $rejOut"
            }
        }
        'Single desecrated affix accepted; dual desecrated affixes (revealed + unrevealed) rejected by --check-only.'
    } $node 'project Node.js'
    Invoke-Check Video 'Caption remap & review Python regressions (VID-01 / VID-03)' {
        $remapPy = Get-RequiredFile 'tools/video-tools/remap-captions.py'
        $reviewPy = Get-RequiredFile 'tools/video-tools/review.py'
        $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', '-c', 'import pathlib, sys; [compile(pathlib.Path(p).read_bytes(), p, ''exec'') for p in sys.argv[1:]]', $remapPy, $reviewPy)
        Invoke-WithTemporaryDirectory {
            param($folder)
            # 1. VID-01: remap-captions.py cross-cut timeline remapping & ASS/SRT/JSON export
            $tlPath = Join-Path $folder 'timeline.json'
            $srcPath = Join-Path $folder 'source.json'
            $prefix = Join-Path $folder 'out'
            Write-FixtureJson $tlPath @{
                schema_version = 1; fps = 30
                clips = @(@{
                    role = 'body'; video_start_seconds = 0.0; audio_start_seconds = 0.0
                    keep = @(
                        @{ start_frame = 0; end_frame = 60; output_start_frame = 0 }
                        @{ start_frame = 120; end_frame = 240; output_start_frame = 60 }
                    )
                })
            }
            Write-FixtureJson $srcPath @{
                captions = @(
                    @{ t0 = 0.2; t1 = 1.5; zh = '第一句正常保留' }
                    @{ t0 = 1.6; t1 = 4.5; zh = '跨剪点测试字幕' }
                )
            }
            $remapMsg = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $remapPy, '--timeline', $tlPath, '--source', $srcPath, '--clock', 'video', '--output-prefix', $prefix)
            $capOut = Read-Json "$prefix.captions.json"
            if (@($capOut.captions).Count -ne 2 -or @($capOut.cut_review).Count -lt 1) {
                throw "Unexpected remap-captions output: $remapMsg"
            }
            if (-not (Test-Path -LiteralPath "$prefix.srt") -or -not (Test-Path -LiteralPath "$prefix.ass")) {
                throw 'remap-captions.py did not produce .srt and .ass outputs.'
            }
            # 2. VID-03: review.py collect valid empty-captions/end-time note, reject out-of-range & tampered hash
            $revDir = Join-Path $folder 'rev'
            $null = [IO.Directory]::CreateDirectory($revDir)
            $dummyVid = Join-Path $revDir 'dummy.mp4'
            $dummyCap = Join-Path $revDir 'captions.json'
            [IO.File]::WriteAllText($dummyVid, 'fixture-video-bytes', $utf8)
            [IO.File]::WriteAllText($dummyCap, '{"captions":[]}', $utf8)
            $vidSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $dummyVid).Hash.ToLowerInvariant()
            $capSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $dummyCap).Hash.ToLowerInvariant()
            $projPath = Join-Path $revDir 'project.json'
            Write-FixtureJson $projPath @{
                project_id = 'test-proj-01'; title = 'Fixture'; version = 'V1'
                video_sha256 = $vidSha; captions_sha256 = $capSha; duration = 10.0
                captions = @(); video_path = 'dummy.mp4'; captions_path = 'captions.json'
            }
            $okNotes = Join-Path $folder 'notes-ok.json'
            Write-FixtureJson $okNotes @{
                project_id = 'test-proj-01'; video_sha256 = $vidSha; captions_sha256 = $capSha
                notes = @(@{ id = 'N1'; caption_id = $null; start = 10.0; end = $null; text = '片尾校验批注' })
            }
            $okOutDir = Join-Path $folder 'collect-ok'
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $reviewPy, 'collect', '--project', $projPath, '--notes', $okNotes, '--out', $okOutDir)
            if (-not (Test-Path -LiteralPath (Join-Path $okOutDir 'changes.json'))) {
                throw 'review.py collect did not produce changes.json for valid end-of-video note.'
            }
            $oobNotes = Join-Path $folder 'notes-oob.json'
            Write-FixtureJson $oobNotes @{
                project_id = 'test-proj-01'; video_sha256 = $vidSha; captions_sha256 = $capSha
                notes = @(@{ id = 'N2'; caption_id = $null; start = 12.0; end = $null; text = '超长越界批注' })
            }
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $reviewPy, 'collect', '--project', $projPath, '--notes', $oobNotes, '--out', (Join-Path $folder 'collect-oob')) 1
            $badHashNotes = Join-Path $folder 'notes-badhash.json'
            Write-FixtureJson $badHashNotes @{
                project_id = 'test-proj-01'; video_sha256 = ('0' * 64); captions_sha256 = $capSha
                notes = @()
            }
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $reviewPy, 'collect', '--project', $projPath, '--notes', $badHashNotes, '--out', (Join-Path $folder 'collect-badhash')) 1
            # 3. VID-05 / VID-09: bilingual gate & single-source subtitle-style.json ASS/CSS calibration
            $styleCfg = Read-Json (Get-RequiredFile 'tools/video-tools/subtitle-style.json')
            if ($styleCfg.zh.css_font_size -ne 31.5 -or $styleCfg.en.css_font_size -ne 16.5) {
                throw "subtitle-style.json missing calibrated CSS font sizes (expected 31.5 / 16.5 for libass 42 / 22)."
            }
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $remapPy, '--timeline', $tlPath, '--source', $srcPath, '--clock', 'video', '--require-bilingual', '--output-prefix', (Join-Path $folder 'out-mono-fail')) 1
            $biSrc = Join-Path $folder 'source-bilingual.json'
            Write-FixtureJson $biSrc @{
                captions = @(
                    @{ id = 'C001'; t0 = 0.2; t1 = 1.5; zh = '双语样式回归校验'; en = 'Bilingual subtitle style regression check.' }
                )
            }
            $biPrefix = Join-Path $folder 'out-bi'
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $remapPy, '--source', $biSrc, '--direct-export', '--require-bilingual', '--output-prefix', $biPrefix)
            $biAss = Get-Content -Raw -Encoding UTF8 -LiteralPath "$biPrefix.ass"
            if ($biAss -notmatch 'Style: Narration,Microsoft YaHei,42,&H004CC2F2') {
                throw 'Bilingual ASS header does not match subtitle-style.json Narration template.'
            }
            if ($biAss -notmatch 'Dialogue: 0,.*,Narration,,0,0,0,,.*\\N\{\\fs22\\b0\\c&H00FFFFFF&\\bord1\.8\\shad1\}') {
                throw 'Bilingual ASS Dialogue line missing Narration style or English override (\b0\bord1.8\shad1).'
            }
        }
        'py_compile OK; remap-captions cross-cut & bilingual ASS style (subtitle-style.json) verified; review.py empty-captions end-note accepted, out-of-range & hash-mismatch rejected.'
    } $python 'bundled servers Python'

    Invoke-Check Video 'Burn-ready gate, audio-post & dark-gold review workbench regression (VID-12/13/14)' {
        $valPy = Get-RequiredFile 'tools/video-tools/validate-burn-ready.py'
        $audPy = Get-RequiredFile 'tools/video-tools/audio-post.py'
        $revHtml = Get-Content -Raw -Encoding UTF8 -LiteralPath (Get-RequiredFile 'tools/video-tools/review.html')
        $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', '-c', 'import pathlib, sys; [compile(pathlib.Path(p).read_bytes(), p, ''exec'') for p in sys.argv[1:]]', $valPy, $audPy)

        # 1. VID-12: dark-gold 100vh paginated inline-note review.html contract + calibrated 1080p SUB_STYLE stage scaling
        foreach ($tok in @('__REVIEW_PROJECT__', '__REVIEW_MEDIA__', '__REVIEW_SUBTITLE_STYLE__', '#0c0e13', '#e4bc62', 'PAGE_SIZE', 'inline-note', 'scheduleSave', 'stage-1080', 'syncStageBox', 'css_font_size', 'margin_v', 'btn-locate-cap', 'locateCurrentCaption')) {
            if ($revHtml -notmatch [regex]::Escape($tok)) {
                throw "review.html missing required dark-gold/zero-lag/1080p-subtitle token: $tok"
            }
        }
        if ($revHtml -match 'clamp\([^)]*vw') {
            throw 'review.html must scale subtitles from SUB_STYLE inside #stage-1080 rather than viewport clamp(...vw).'
        }

        # 2. VID-13: audio-post.py BGM filter must NEVER contain vocal-pocket EQ, sidechain ducking, or post-mix limiter/loudnorm after amix
        $bgmFlt = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $audPy, 'build-bgm-filter', '--duration', '120')
        if ($bgmFlt -match 'highpass|lowpass|equalizer|sidechaincompress|acompressor') {
            throw "audio-post.py build-bgm-filter violated VID-13 (unexpected EQ/ducking filter): $bgmFlt"
        }
        if ($bgmFlt -match 'amix=.*(alimiter|loudnorm|acompressor)') {
            throw "audio-post.py build-bgm-filter violated VID-13 (post-mix limiter/loudnorm after amix pumps constant BGM): $bgmFlt"
        }
        if ($bgmFlt -notmatch 'volume=-8\.50dB') {
            throw "audio-post.py default podcast BGM target (-40 LUFS from -31.5 LUFS -> -8.50dB) drifted: $bgmFlt"
        }

        Invoke-WithTemporaryDirectory {
            param($folder)
            # 3. ASS Dialogue style mismatch MUST FAIL (exit 1); matching Zh/En MUST PASS (exit 0)
            $badAss = Join-Path $folder 'bad.ass'
            [IO.File]::WriteAllText($badAss, "[V4+ Styles]`nStyle: Narration,Microsoft YaHei,42,&H004CC2F2`n[Events]`nDialogue: 0,0:00:00.00,0:00:01.00,Zh,,0,0,0,,测试`n", $utf8)
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--ass', $badAss) 1

            $goodAss = Join-Path $folder 'good.ass'
            [IO.File]::WriteAllText($goodAss, "[V4+ Styles]`nStyle: Zh,Microsoft YaHei,36,&H004CC2F2`nStyle: En,Microsoft YaHei,20,&H00FFFFFF`n[Events]`nDialogue: 0,0:00:00.00,0:00:01.00,Zh,,0,0,0,,测试`nDialogue: 0,0:00:00.00,0:00:01.00,En,,0,0,0,,Test`n", $utf8)
            $goodCap = Join-Path $folder 'good.captions.json'
            Write-FixtureJson $goodCap @{ captions = @(@{ id = 'C001'; t0 = 0.0; t1 = 1.0; zh = '测试'; en = 'Test' }) }

            # 4. Frozen static image > 35s MUST FAIL (exit 1)
            $dummyImg = Join-Path $folder 'card.png'
            [IO.File]::WriteAllBytes($dummyImg, @(137, 80, 78, 71))
            $badOv = Join-Path $folder 'bad-ov.json'
            Write-FixtureJson $badOv @{ overlays = @(@{ id = 'OV-1'; asset_type = 'image'; t0 = 0; t1 = 180; asset_rel = 'card.png' }) }
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--overlays', $badOv) 1

            $goodOv = Join-Path $folder 'good-ov.json'
            Write-FixtureJson $goodOv @{ overlays = @(@{ id = 'OV-1'; asset_type = 'motion_clip'; t0 = 0; t1 = 24; asset_rel = 'card.png' }) }
            $goodLoud = Join-Path $folder 'good-loud.json'
            Write-FixtureJson $goodLoud @{ input_i = '-14.31'; input_tp = '-1.04'; input_lra = '4.80' }
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--captions', $goodCap, '--ass', $goodAss, '--overlays', $goodOv, '--loudness', $goodLoud)

            # 5. VID-14: audio-post.py check-dropouts MUST FAIL on a synthetic -15 dB speech dropout & PASS on clean WAV
            $dryWav = Join-Path $folder 'dry.wav'
            $dropWav = Join-Path $folder 'drop.wav'
            $genPy = 'import math, struct, sys, wave; sr=16000; n=sr*2; s=[int(8000*math.sin(2*math.pi*440*i/sr)) for i in range(n)]; w=wave.open(sys.argv[1],''wb''); w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(struct.pack(f''<{n}h'',*s)); w.close(); s2=[int(v*0.18) if sr//2<=i<sr else v for i,v in enumerate(s)]; w2=wave.open(sys.argv[2],''wb''); w2.setnchannels(1); w2.setsampwidth(2); w2.setframerate(sr); w2.writeframes(struct.pack(f''<{n}h'',*s2)); w2.close()'
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', '-c', $genPy, $dryWav, $dropWav)
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $audPy, 'check-dropouts', '--dry', $dryWav, '--processed', $dropWav) 1
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $audPy, 'check-dropouts', '--dry', $dryWav, '--processed', $dryWav)
        }
        'review.html dark-gold/paginated verified; validate-burn-ready rejects bad ASS & 180s static image; audio-post enforces zero-EQ BGM & rejects -15dB speech dropouts.'
    } $python 'bundled servers Python'

    Invoke-Check Video 'Motion Bezier intersection solver regression (VID-15)' {
        $mh = Get-RequiredFile 'tools/video-tools/motion-helpers.mjs'
        $out = Invoke-LocalCommand $node @('--input-type=module', '-e', 'import { pathToFileURL } from ''node:url''; const { solveCubicBezierIntersection } = await import(pathToFileURL(process.argv[1]).href); const r = solveCubicBezierIntersection([[402,155],[560,210],[820,315],[1170,355]], [[402,290],[580,150],[840,95],[1170,76]]); if (Math.abs(r.x-541.4)>0.6 || Math.abs(r.y-204.5)>0.6) throw new Error(''Bad intersection: ''+JSON.stringify(r)); console.log(JSON.stringify(r));', $mh)
        "Solved MV-03 cubic Bezier intersection accurately: $out"
    } $node 'node'

    Invoke-Check Video 'Subtitle plate engine, BT.709 RGB burn filter & Stage 5 review gate regression (VID-16)' {
        $pePy = Get-RequiredFile 'tools/video-tools/plate-engine.py'
        $valPy = Get-RequiredFile 'tools/video-tools/validate-burn-ready.py'
        $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', '-c', 'import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_bytes(), sys.argv[1], ''exec'')', $pePy)

        # 1. Burn filter must explicitly pair bt709 -> rgba -> overlay=format=rgb -> bt709
        $burnFlt = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $pePy, 'build-burn-filter', '--ass', 'test.ass')
        foreach ($tok in @('in_color_matrix=bt709', 'format=rgba', 'format=rgb', 'out_color_matrix=bt709', 'format=yuv420p')) {
            if ($burnFlt -notmatch [regex]::Escape($tok)) {
                throw "plate-engine.py build-burn-filter missing required BT.709/RGB token ($tok): $burnFlt"
            }
        }

        Invoke-WithTemporaryDirectory {
            param($folder)
            $tplPlate = Join-Path $folder 'plate.png'
            $null = Invoke-LocalCommand $python @('-I','-B','-c',"from PIL import Image;import sys;im=Image.new('RGBA',(1720,116),(20,20,20,255));im.paste((200,164,76,255),(0,4,1720,7));im.save(sys.argv[1])",$tplPlate)
            $goodDir = Join-Path $folder 'good_plate'
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $pePy, 'slice', '--template', $tplPlate, '--out-dir', $goodDir)
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $pePy, 'verify-slices', '--plate-dir', $goodDir)
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--plate-dir', $goodDir)

            # 3. Opaque interior (interior-opacity=1.0) MUST FAIL verify-slices & validate-burn-ready
            $opaqueDir = Join-Path $folder 'opaque_plate'
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $pePy, 'slice', '--template', $tplPlate, '--out-dir', $opaqueDir, '--interior-opacity', '1.0')
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--plate-dir', $opaqueDir) 1

            # 4. Stage 5 review HTML missing rAF or caption textarea MUST FAIL validate-burn-ready --review-html
            $badRev = Join-Path $folder 'bad_review.html'
            [IO.File]::WriteAllText($badRev, '<html><script>vid.addEventListener("timeupdate", updateFrame);</script></html>', $utf8)
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--review-html', $badRev) 1

            # 5. Canonical overlay-review.py + overlay-review.html MUST generate a valid Stage 5 workbench that PASSES validate-burn-ready
            $ovRevPy = Get-RequiredFile 'tools/video-tools/overlay-review.py'
            $null = Get-RequiredFile 'tools/video-tools/overlay-review.html'
            $dummyMp4 = Join-Path $folder 'master.mp4'
            [IO.File]::WriteAllBytes($dummyMp4, @(0, 0, 0, 24))
            $fixMan = Join-Path $folder 'manifest.json'
            Write-FixtureJson $fixMan @{ manifest_version = 'V1'; episode = 'Test'; bound_files = @{ clean_master_video = @{ path = 'master.mp4'; duration_seconds = 10 } }; overlays = @(@{ id = 'SUB-01'; type = 'subtitle'; name = 'Sub'; t0 = 0; t1 = 5; status = '待审' }) }
            $fixCap = Join-Path $folder 'caps.json'
            Write-FixtureJson $fixCap @{ captions = @(@{ id = 'C001'; t0 = 0.5; t1 = 2.0; zh = '测试'; en = 'Test' }) }
            $genRev = Join-Path $folder 'stage5.html'
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $ovRevPy, '--manifest', $fixMan, '--captions', $fixCap, '--out', $genRev)
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--review-html', $genRev)
        }
        'plate-engine slice/verify-slices/BT.709 RGB filter & overlay-review.py generator verified; opaque plate & degraded review HTML rejected.'
    } $python 'bundled servers Python'

    Invoke-Check Video 'Rough-cut prep, valley snap, seam reel & caption energy alignment (VID-17)' {
        $rmsPy = Get-RequiredFile 'tools/video-tools/roughcut_rms.py'
        $prepPy = Get-RequiredFile 'tools/video-tools/roughcut-prep.py'
        $chkPy = Get-RequiredFile 'tools/video-tools/roughcut-check.py'
        $remapPy = Get-RequiredFile 'tools/video-tools/remap-captions.py'
        $ffmpegExe = Get-RequiredFile 'tools/video-tools/ffmpeg/bin/ffmpeg.exe'
        $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', '-c', 'import pathlib, sys; [compile(pathlib.Path(p).read_bytes(), p, ''exec'') for p in sys.argv[1:]]', $rmsPy, $prepPy, $chkPy)

        Invoke-WithTemporaryDirectory {
            param($folder)
            # 1. Synthetic 10 ms RMS fixture:
            #    - 0.00-0.60s speech (-18 dB), 0.60-0.80s valley (-60 dB), 0.80-0.90s residual syllable spike (-20 dB),
            #      0.90-1.05s valley (-60 dB), 1.05-1.50s cut speech (-18 dB), 1.50-1.80s valley (-60 dB), 1.80-3.00s speech (-18 dB)
            $db = for ($i = 0; $i -lt 300; $i++) {
                if ($i -lt 60) { -18.0 }
                elseif ($i -lt 80) { -60.0 }
                elseif ($i -lt 90) { -20.0 }
                elseif ($i -lt 105) { -60.0 }
                elseif ($i -lt 150) { -18.0 }
                elseif ($i -lt 180) { -60.0 }
                else { -18.0 }
            }
            $rmsJson = Join-Path $folder 'rms-10ms.json'
            Write-FixtureJson $rmsJson @{ schema_version = 1; sample_rate = 16000; hop_ms = 10; win_ms = 20; duration = 3.0; db = $db }

            # 1a. Cut starting at 1.00s (valley at 1.00s, right after 0.80-0.90s residual spike!) MUST raise WARN_RESIDUAL_SPIKE_BEFORE
            $cutsIn = Join-Path $folder 'cuts-in.json'
            $cutsOut = Join-Path $folder 'cuts-out.json'
            Write-FixtureJson $cutsIn @(@{ start = 1.10; end = 1.60; reason = 'test residual spike and valley snap' })
            $snapOut = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $chkPy, 'snap-cuts', '--cuts', $cutsIn, '--rms', $rmsJson, '--out', $cutsOut, '--json')
            $snapObj = $snapOut | ConvertFrom-Json
            if ($snapObj.cuts[0].snapped[0] -ge 1.06) {
                throw "snap-cuts failed to snap start 1.10s into nearby quiet valley: $snapOut"
            }
            if (($snapObj.cuts[0].flags -join ',') -notmatch 'WARN_RESIDUAL_SPIKE_BEFORE') {
                throw "snap-cuts failed to flag isolated residual syllable before cut: $snapOut"
            }

            # 2. remap-captions.py --align-rms MUST trim leading/trailing dead-air silence
            $alignDb = for ($i = 0; $i -lt 300; $i++) {
                if ($i -ge 50 -and $i -lt 140) { -18.0 } else { -60.0 }
            }
            $alignRms = Join-Path $folder 'align-rms.json'
            Write-FixtureJson $alignRms @{ schema_version = 1; sample_rate = 16000; hop_ms = 10; win_ms = 20; duration = 3.0; db = $alignDb }
            $alignSrc = Join-Path $folder 'align-src.json'
            Write-FixtureJson $alignSrc @{
                captions = @(@{ id = 'C001'; t0 = 0.20; t1 = 1.80; zh = '能量边界自动对齐'; en = 'Energy boundary auto alignment.' })
            }
            $alignPrefix = Join-Path $folder 'aligned'
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $remapPy, '--source', $alignSrc, '--direct-export', '--require-bilingual', '--align-rms', $alignRms, '--output-prefix', $alignPrefix)
            $alignedDoc = Read-Json "$alignPrefix.captions.json"
            $c0 = $alignedDoc.captions[0]
            if ($c0.t0 -lt 0.40 -or $c0.t1 -gt 1.60) {
                throw "remap-captions --align-rms did not tighten leading/trailing silence (got t0=$($c0.t0), t1=$($c0.t1))"
            }

            # 3. roughcut-check.py audit + --seam-reel on a 2s synthetic MP4
            $testMp4 = Join-Path $folder 'test-roughcut.mp4'
            $null = Invoke-LocalCommand $ffmpegExe @('-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=black:s=1920x1080:r=30:d=2', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo:d=2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k', '-shortest', $testMp4)
            $tlPath = Join-Path $folder 'test-roughcut.timeline.json'
            Write-FixtureJson $tlPath @{
                schema_version = 1; fps = 30; output_frames = 60
                clips = @(@{
                    role = 'body'; video_start_seconds = 0.0; audio_start_seconds = 0.0
                    keep = @(
                        @{ start_frame = 0; end_frame = 30; output_start_frame = 0 }
                        @{ start_frame = 60; end_frame = 90; output_start_frame = 30 }
                    )
                    removed = @(@{ start_frame = 30; end_frame = 60; reason = 'synthetic seam' })
                })
            }
            $reelPath = Join-Path $folder 'seams.wav'
            $audOut = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $chkPy, 'audit', '--video', $testMp4, '--timeline', $tlPath, '--captions-prefix', $alignPrefix, '--require-bilingual', '--seam-reel', $reelPath)
            $audObj = $audOut | ConvertFrom-Json
            if (-not $audObj.ok -or $audObj.seams_count -ne 1 -or -not (Test-Path -LiteralPath $reelPath) -or -not (Test-Path -LiteralPath "$reelPath.txt")) {
                throw "roughcut-check audit / seam-reel failed: $audOut"
            }
        }
        'py_compile OK; snap-cuts valley snap & residual-syllable guard verified; remap-captions --align-rms tightened silence; audit + single seam reel passed.'
    } $python 'bundled servers Python'

    Invoke-Check Video 'Overlay motion keyframes, progressive steps & UI occlusion audit regression (VID-18)' {
        $omPy = Get-RequiredFile 'tools/video-tools/overlay-motion.py'
        $valPy = Get-RequiredFile 'tools/video-tools/validate-burn-ready.py'
        $ovHtml = Get-Content -Raw -Encoding UTF8 -LiteralPath (Get-RequiredFile 'tools/video-tools/overlay-review.html')
        $ffmpegExe = Get-RequiredFile 'tools/video-tools/ffmpeg/bin/ffmpeg.exe'
        $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', '-c', 'import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_bytes(), sys.argv[1], ''exec'')', $omPy)

        foreach ($tok in @('evalOverlayPos', 'easeOverlay', 'ext-ov-step', 'step-on')) {
            if ($ovHtml -notmatch [regex]::Escape($tok)) {
                throw "overlay-review.html missing required VID-18 keyframe/step token: $tok"
            }
        }

        Invoke-WithTemporaryDirectory {
            param($folder)
            # 1. Create two tiny valid RGBA PNG step cards + a 4s synthetic 1080p master MP4
            $step1 = Join-Path $folder 'step1.png'
            $step2 = Join-Path $folder 'step2.png'
            $master = Join-Path $folder 'master.mp4'
            $null = Invoke-LocalCommand $ffmpegExe @('-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=0x224488@0.9:s=300x160', '-frames:v', '1', $step1)
            $null = Invoke-LocalCommand $ffmpegExe @('-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=0x885522@0.9:s=300x160', '-frames:v', '1', $step2)
            $null = Invoke-LocalCommand $ffmpegExe @('-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=0x151820:s=1920x1080:r=30:d=4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', $master)

            # 2. Valid progressive + keyframed manifest (dwell 2.2s on left x=510, smooth move to x=955 over 0.4s)
            $goodMan = Join-Path $folder 'good-manifest.json'
            Write-FixtureJson $goodMan @{
                manifest_version = 'V1'
                overlays = @(@{
                    id = 'FX-04'; type = 'fx_card'; reveal_mode = 'progressive'; t0 = 0.2; t1 = 3.8
                    rect_1080p = @{ x = 510; y = 112; w = 300; h = 160 }
                    keyframes = @(
                        @{ t = 0.2; x = 510; y = 112 }
                        @{ t = 2.4; x = 510; y = 112 }
                        @{ t = 2.8; x = 955; y = 112; ease = 'easeOutCubic' }
                    )
                    steps = @(
                        @{ t0 = 0.2; t1 = 2.6; asset = 'step1.png'; label = 'Step 1 premise' }
                        @{ t0 = 2.6; t1 = 3.8; asset = 'step2.png'; label = 'Step 2 result' }
                    )
                })
            }

            # 2a. Verify eval-pos midpoint easeOutCubic math: at t=2.6 (u=0.5), x = 510 + 445*(1-0.125) = 899.38
            $evOut = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $omPy, 'eval-pos', '--manifest', $goodMan, '--id', 'FX-04', '--t', '2.6')
            $evObj = $evOut | ConvertFrom-Json
            if ([math]::Abs($evObj.rect.x - 899.38) -gt 0.1 -or $evObj.step -ne 1) {
                throw "overlay-motion eval-pos mismatch: $evOut"
            }

            # 2b. Verify build-filter produces valid FFmpeg expression that actually renders with exit 0
            $fltOut = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $omPy, 'build-filter', '--manifest', $goodMan, '--id', 'FX-04')
            $fltObj = $fltOut | ConvertFrom-Json
            $burned = Join-Path $folder 'burned.mp4'
            $fc = "[0:v]format=rgba[v0];`n$($fltObj.filter_graph);`n[v1]format=yuv420p[vout]"
            $null = Invoke-LocalCommand $ffmpegExe @('-y', '-hide_banner', '-loglevel', 'error', '-i', $master, '-loop', '1', '-i', $step1, '-loop', '1', '-i', $step2, '-filter_complex', $fc, '-map', '[vout]', '-t', '4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', $burned)
            if (-not (Test-Path -LiteralPath $burned)) { throw 'FFmpeg failed to render overlay-motion build-filter output.' }

            # 2c. Verify occlusion-sheet generates non-empty JPEG and passes validate-burn-ready
            $occSheet = Join-Path $folder 'occlusion-audit.jpg'
            $occOut = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $omPy, 'occlusion-sheet', '--video', $master, '--manifest', $goodMan, '--out', $occSheet)
            $occObj = $occOut | ConvertFrom-Json
            if (-not $occObj.ok -or -not (Test-Path -LiteralPath $occSheet)) { throw "occlusion-sheet failed: $occOut" }
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--overlays', $goodMan, '--occlusion-sheet', $occSheet)

            # 3. Negative gates: early move (<2.0s dwell) & short-span ping-pong (>=2 moves) MUST FAIL (exit 1)
            $earlyMan = Join-Path $folder 'early-move.json'
            Write-FixtureJson $earlyMan @{
                overlays = @(@{
                    id = 'FX-EARLY'; type = 'fx_card'; t0 = 0.0; t1 = 4.0; asset = 'step1.png'
                    rect_1080p = @{ x = 510; y = 112; w = 300; h = 160 }
                    keyframes = @(@{ t = 0.0; x = 510; y = 112 }, @{ t = 0.8; x = 510; y = 112 }, @{ t = 1.2; x = 955; y = 112 })
                })
            }
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--overlays', $earlyMan) 1

            $pingPongMan = Join-Path $folder 'pingpong.json'
            Write-FixtureJson $pingPongMan @{
                overlays = @(@{
                    id = 'FX-PP'; type = 'fx_card'; t0 = 0.0; t1 = 10.0; asset = 'step1.png'
                    rect_1080p = @{ x = 510; y = 112; w = 300; h = 160 }
                    keyframes = @(
                        @{ t = 0.0; x = 510; y = 112 }, @{ t = 3.0; x = 510; y = 112 }, @{ t = 3.4; x = 955; y = 112 },
                        @{ t = 6.0; x = 955; y = 112 }, @{ t = 6.4; x = 510; y = 112 }
                    )
                })
            }
            $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $valPy, '--overlays', $pingPongMan) 1
        }
        'overlay-motion eval-pos/build-filter(FFmpeg rendered)/occlusion-sheet & overlay-review keyframes+steps verified; early-move & ping-pong rejected.'
    } $python 'bundled servers Python'

    $pillowPython=$python
    Invoke-Check Knowledge 'Manifest-only local delivery catalog' {
        $log=Invoke-LocalCommand $python @('-I','-B','-X','utf8','poe-knowledge/test_delivery_catalog.py','-v')
        if ($log -notmatch 'Ran (\d+) tests?' -or [int]$Matches[1] -lt 16) {throw "Catalog regression incomplete: $log"}
        $count=[int]$Matches[1]
        if ($log -match 'skipped=') {
            if ($log -notmatch 'OK \(skipped=1\)' -or $log -notmatch 'test_real_symlinks_when_supported.*skipped .*Windows privilege 1314') {throw "Unexpected skip: $log"}
            "$($count-1) passed. 1 optional real symlink case SKIPPED (Windows 1314). NTFS junction, hardlink, simulated symlink and hidden files verified."
        } else { "$count delivery catalog cases passed" }
    } $python 'project Python'
    Invoke-Check Knowledge 'Icon refresh regression tests' {
        Push-Location -LiteralPath 'poe-knowledge'
        try {
            $null = Get-RequiredFile 'test_sync_icons.py'
            $summary = Invoke-LocalCommand $pillowPython @('-B', '-X', 'utf8', '-m', 'unittest', 'test_sync_icons')
            if ($summary -notmatch '(?m)^Ran ([1-9]\d*) tests?') { throw 'No icon regression tests ran.' }
            "$($Matches[1]) tests passed."
        } finally { Pop-Location }
    } $pillowPython 'project Python with Pillow'
    Invoke-Check Knowledge 'Local icon index state and integrity if populated' {
        Push-Location -LiteralPath 'poe-knowledge'
        try {
            $script = Get-RequiredFile 'sync_icons.py'
            $idx=Get-Content -LiteralPath (Get-RequiredFile 'icon-index.json') -Raw -Encoding UTF8
            if ($idx -match '^\s*\[\s*\]\s*$') {
                'NEEDS_SYNC - empty index confirmed. No downloaded icons verified.'
            } else {
                Invoke-LocalCommand $pillowPython @('-B', '-X', 'utf8', $script, '--verify-local')
            }
        } finally { Pop-Location }
    } $pillowPython 'project Python with Pillow'
    Invoke-Check Knowledge 'Wiki refresh regression tests' {
        Push-Location -LiteralPath 'poe-knowledge'
        try {
            $null = Get-RequiredFile 'test_sync_mechanics_wiki.py'
            $summary = Invoke-LocalCommand $python @('-B', '-X', 'utf8', '-m', 'unittest', 'test_sync_mechanics_wiki')
            if ($summary -notmatch '(?m)^Ran ([1-9]\d*) tests?') { throw 'No Wiki regression tests ran.' }
            "$($Matches[1]) tests passed."
        } finally { Pop-Location }
    } $python 'bundled servers Python'
    Invoke-Check Knowledge 'PoE1 & PoE2 PoB Lua excerpts sync guard (POE-14)' {
        $syncExcerpts = Get-RequiredFile 'poe-knowledge/sync_pob_excerpts.py'
        Invoke-LocalCommand $python @('-B', '-X', 'utf8', $syncExcerpts, '--verify')
    } $python 'bundled servers Python'
    Invoke-Check Tools 'Route A PoE1 & PoE2 headless PoB bridge (pob-bridge)' {
        $bridge = Get-RequiredFile 'tools/poe-kit/pob-bridge/pob_bridge.cmd'
        $bHelp = Invoke-LocalCommand $bridge @('--help')
        if ($bHelp -notmatch '--game' -or $bHelp -notmatch 'inspect' -or $bHelp -notmatch '--save-xml') {
            throw "pob_bridge.cmd --help did not report expected options (--game/inspect/--save-xml): $bHelp"
        }
        # 1. Live PoE2 & PoE1 headless inspect self-tests
        $verNotes = [Collections.Generic.List[string]]::new()
        foreach ($g in @('poe2', 'poe1')) {
            $inspectRaw = Invoke-LocalCommand $bridge @('--game', $g, '--mode', 'inspect', '--self-test')
            $inspectObj = $inspectRaw | ConvertFrom-Json
            if (-not $inspectObj.ok -or $inspectObj.mode -ne 'inspect' -or -not $inspectObj.pob_version -or -not $inspectObj.tree_version) {
                throw "pob_bridge.cmd --game $g --mode inspect --self-test returned invalid payload: $inspectRaw"
            }
            if ($null -eq $inspectObj.offense -or $null -eq $inspectObj.defense -or $null -eq $inspectObj.skills -or $null -eq $inspectObj.tree) {
                throw "pob_bridge.cmd --game $g --mode inspect missing required sections (offense/defense/skills/tree)."
            }
            $verNotes.Add("${g}=$($inspectObj.pob_version)/tree:$($inspectObj.tree_version)")
        }
        # 2. poe.ninja URL routing & character-page guard regression
        $routeRaw = Invoke-LocalCommand $bridge @('--self-test-routes')
        $routeObj = $routeRaw | ConvertFrom-Json
        if (-not $routeObj.ok -or $routeObj.mode -ne 'self-test-routes') {
            throw "pob_bridge.cmd --self-test-routes failed: $routeRaw"
        }
        "pob_bridge.cmd inspect OK ($($verNotes -join ', ')); poe.ninja route & character-page guards passed."
    }
    Invoke-Check Tools 'PoE2 headless passive tree solver (passive-solver)' {
        $psCmd = Get-RequiredFile 'tools/poe-kit/passive-solver/passive_solver.cmd'
        $infoRaw = Invoke-LocalCommand $psCmd @('info')
        $infoObj = $infoRaw | ConvertFrom-Json
        if (-not $infoObj.ok -or $infoObj.tree_drift -or $infoObj.counts.sockets -ne 60) {
            throw "passive_solver.cmd info reported drift or invalid state: $infoRaw"
        }
        $stOut = Invoke-LocalCommand $psCmd @('self-test')
        "passive_solver.cmd ($($infoObj.cli_version), tree $($infoObj.tree_version), 60 sockets, drift=false) self-test OK."
    }
    Invoke-Check Tools 'Static card renderer 7-template smoke check (card-renderer)' {
        $renderMjs = Get-RequiredFile 'tools/card-renderer/render-card.mjs'
        $tplIndex = Get-RequiredFile 'tools/card-renderer/templates/index.mjs'
        $null = Invoke-LocalCommand $node @('--check', $renderMjs)
        $jsSmoke = @'
import { pathToFileURL } from 'node:url';
const { buildDocument } = await import(pathToFileURL(process.argv[2]).href);
const gear = { game:'poe2', patch:'1.0.0', rarity:'rare', slotLabel:'胸甲', name:'测试胸甲', base:'華麗鎧甲', itemLevel:'82', prefixes:[{tier:'T1',kind:'normal',text:'+200 最大生命'}], suffixes:[{tier:'T1',kind:'desecrated',text:'+12% 精魂保留效用'}] };
const skillSingle = { game:'poe2', name:'熔火噴濺', enName:'Molten Shower', color:'str', tags:['攻擊','範圍'], stats:['冷卻時間: 0.25 秒'], lines:['發射熔岩彈'] };
const skillLinks = { game:'poe2', title:'技能连法', groups:[{ skill:'電弧', color:'int', supports:[{name:'施法迴響', color:'int'}] }] };
const summary = { title:'要点', sections:[{ title:'阶段1', points:['抗性75%'] }] };
const compare = { title:'对比', items:[{ title:'A', points:[{type:'pro',text:'便宜'}] }, { title:'B', recommended:true, points:[{type:'pro',text:'毕业'}] }] };
const cases = [['gear-large', gear], ['gear-small', gear], ['skill-large', skillSingle], ['skill-small', skillSingle], ['skill-links', skillLinks], ['summary', summary], ['compare', compare]];
for (const [tpl, data] of cases) {
  const html = buildDocument(tpl, data, { game:'poe2', baseDir: process.cwd() });
  if (!html || !html.includes('id="card-root"')) throw new Error('Invalid HTML for template ' + tpl);
}
console.log('7/7 card templates built valid #card-root HTML');
'@
        Invoke-WithTemporaryDirectory -BasePath $PSScriptRoot -Run {
            param($folder)
            $smokeMjs = Join-Path $folder 'card_smoke.mjs'
            [IO.File]::WriteAllText($smokeMjs, $jsSmoke, $utf8)
            $out = Invoke-LocalCommand $node @($smokeMjs, $tplIndex)
            "render-card.mjs syntax OK; $out."
        }
    } $node 'project Node.js'
    Invoke-Check Tools 'PoE2 build legality & guide linter regression (POE-21/22)' {
        $py = Get-RequiredFile 'tools/poe-kit/servers/Scripts/python.exe'
        $pobPy = Get-RequiredFile 'tools/poe-kit/pob-bridge/pob_bridge.py'
        $guidePy = Get-RequiredFile 'tools/poe-kit/audit_guide.py'
        $null = Invoke-LocalCommand $py @('-m', 'py_compile', $pobPy, $guidePy)
        Invoke-WithTemporaryDirectory {
            param($tmp)
            $testScript = Join-Path $tmp 'test_poe2_audits.py'
            $code = @'
import sys, pathlib
workspace = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(workspace / "tools/poe-kit/pob-bridge"))
sys.path.insert(0, str(workspace / "tools/poe-kit"))
import pob_bridge, audit_guide

# 1. Negative test: audit_build catches Str deficit, Spirit overflow, disconnected ascendancy, EF conflict, self-hit risk
bad_calc = {
    "attributes": {"Str": 139, "ReqStr": 163, "Dex": 82, "ReqDex": 80, "Int": 432, "ReqInt": 147},
    "defense": {"Spirit": 60, "SpiritUnreserved": -30, "Armour": 0},
}
bad_details = {
    "tree": {"nodes": [36365, 22661, 30233, 30100, 38813, 3223, 7068]},
    "config": {"customMods": "Gain 1 Rage on Hit"},
    "skills": [
        {"enabled": True, "slot": "Body Armour", "gems": [{"name": "Shadow Illusion", "enabled": True}, {"name": "Elemental Focus", "enabled": True}]},
        {"enabled": True, "slot": "", "gems": [{"name": "Herald of Ice", "enabled": True}]},
        {"enabled": True, "slot": "Gloves", "gems": [{"name": "Siren's Scales", "level": 14, "enabled": True}]},
    ],
}
res_bad = pob_bridge.audit_build(bad_calc, bad_details, "<PathOfBuilding2/>", game="poe2")
err_codes = {e["code"] for e in res_bad["errors"]}
warn_codes = {w["code"] for w in res_bad["warnings"]}
assert not res_bad["passed"], "Expected bad build to fail audit"
assert {"ATTR_REQ_DEFICIT", "SPIRIT_OVERFLOW", "ASCENDANCY_DISCONNECTED"}.issubset(err_codes), err_codes
assert {"SIMULATED_CUSTOM_MODS", "SUPPORT_CONFLICT_ELEMENTAL_FOCUS", "QUEENS_PROCESSION_SELF_HIT_RISK"}.issubset(warn_codes), warn_codes

# 2. Positive test: legal 8-pt Ritualist + sufficient Str/Spirit/Armour/Siren22 passes cleanly
good_calc = {
    "attributes": {"Str": 170, "ReqStr": 163, "Dex": 90, "ReqDex": 80, "Int": 300, "ReqInt": 147},
    "defense": {"Spirit": 150, "SpiritUnreserved": 60, "Armour": 650},
}
good_details = {
    "tree": {"nodes": [36365, 22661, 30233, 30100, 38813, 17058, 34785, 3223, 7068]},
    "config": {},
    "skills": [
        {"enabled": True, "slot": "Body Armour", "gems": [{"name": "Shadow Illusion", "enabled": True}, {"name": "Elemental Penetration", "enabled": True}]},
        {"enabled": True, "slot": "Gloves", "gems": [{"name": "Siren's Scales", "level": 20, "enabled": True}, {"name": "Cold Mastery", "enabled": True}, {"name": "Physical Mastery", "enabled": True}]},
    ],
}
res_good = pob_bridge.audit_build(good_calc, good_details, "<PathOfBuilding2/>", game="poe2")
assert res_good["passed"] and res_good["warning_count"] == 0, res_good

# 3. Guide linter negative & positive tests
bad_md = "### 1. 路线 A 实测面板\n对照你截图里，冰冷調和 和 冰冷同調，全程 0 蓝耗，白嫖。\n"
g_bad = audit_guide.audit_markdown(bad_md)
g_err = {e["code"] for e in g_bad["errors"]}
g_warn = {w["code"] for w in g_bad["warnings"]}
assert {"INTERNAL_JARGON", "CONVERSATION_RESIDUE", "TERMINOLOGY_DRIFT", "DOC02_DIGIT_DOT_HEADING", "MISSING_FOOTER_SIGNATURE"}.issubset(g_err), g_err
assert {"SIM_LIVE_CONFLATION", "OVERCLAIM_TONE"}.issubset(g_warn), g_warn

good_md = "### PoB 模拟对比\n主力爆炸循环不主动耗蓝，但海妖之鱗会持续消耗魔力。\n\n*iAhri-Agent-Share*\n"
g_good = audit_guide.audit_markdown(good_md)
assert g_good["passed"] and g_good["warning_count"] == 0, g_good
print("POE2_AUDIT_REGRESSION_OK")
'@
            [IO.File]::WriteAllText($testScript, $code, $utf8)
            $out = Invoke-LocalCommand $py @($testScript,$workspace)
            if ($out -notmatch 'POE2_AUDIT_REGRESSION_OK') { throw "Unexpected test output: $out" }
        }
        "pob_bridge audit_build (6 checks) & audit_guide.py (7 checks) negative/positive regressions passed."
    }

    Invoke-Check Documents 'Icon aliases and game isolation (DOC-04)' {
        $null=Invoke-LocalCommand $node @('--test','tools/card-renderer/lib/test-icon-resolution.mjs')
        'Alias, language, ambiguity and cross-game regression tests passed'
    } $node 'project Node.js'
    Invoke-Check Documents 'Document templates and guide workflow' {
        foreach ($path in 'templates/doc/crafting-v4/crafting-sample.html','templates/doc/guide-sample/guide-sample.html') {
            $html=Get-Content -LiteralPath (Get-RequiredFile $path) -Raw -Encoding UTF8
            if ($html -notmatch '<style>' -or $html -notmatch '<nav>') {throw $path}
        }
        'Both HTML templates have navigation and styles'
    }
    Invoke-Check Tools 'API, skills, registry and issue coverage' {
        Invoke-LocalCommand $python @('-B','-I','-X','utf8','workflows/check.py')
        $v=& ./tools/resolve-template.ps1 -ValidateRegistry -Json | ConvertFrom-Json
        if ($v.status -ne 'VALIDATE_OK') {throw ($v.errors -join ',')}
        "Registered $($v.template_count) templates. Local media pending: $($v.pending_assets.Count)"
    }
    Invoke-Check Tools 'Equipment Agent public release self-test' {
        $a=Get-RequiredFile 'tools/poe-kit/craft-planner-agent/craft-planner-agent.exe'
        $out=Invoke-LocalCommand $a @('--self-check')
        $patch=(Read-Json 'poe-knowledge/versions.json').poe2.version
        if ($out -notmatch 'SELF_CHECK_OK' -or $out.Split(' ') -notcontains "version=$patch") {throw $out}
        $out
    }
    Invoke-Check Tools 'MCP initialization, tools and public database' {
        Invoke-LocalCommand $python @('-I','-B','-X','utf8','deploy/probe_mcp.py')
    }
    Invoke-Check Tools 'Stash search and batch compression' {
        $res=Invoke-LocalCommand $python @('-I','-B','-X','utf8','-m','unittest','discover','-s','tools','-p','test_stash*.py')
        if ($res -notmatch 'Ran (\d+) tests' -or [int]$Matches[1] -lt 23) {throw 'Missing stash tests'}
        "$($Matches[1]) tests"
    }
    Invoke-Check Tools 'Deployment, template media and import regressions' {
        foreach ($test in 'test_bootstrap','test_pob_path','test_setup','test_knowledge','test_starter_kb','test_starter_wiki','test_starter_detail','test_import_assets','test_empty_kb','test_extended') {
            $res = Invoke-LocalCommand $python @('-I','-B','-X','utf8',"deploy/$test.py")
            if ($res -notmatch '(?m)^Ran ([1-9]\d*) tests?\b' -or $res -match 'skipped=') { throw $res }
            "$test $($Matches[1])"
        }
        Invoke-LocalCommand 'powershell.exe' @('-NoProfile','-ExecutionPolicy','Bypass','-File','deploy/test_bumper.ps1')
    }
    Invoke-Check Tools 'Historical prediction replay (POE-26)' {
        $samples=@(@{Observed=2;Value=1},@{Observed=4;Value=2})
        $ok=& ./workflows/compare-predictions.ps1 $samples {param($s) $s.Value*2}
        $bad=& ./workflows/compare-predictions.ps1 $samples {param($s) $s.Value+1}
        if (!$ok.Consistent -or $bad.Conflicts.Count -ne 1) { throw 'Bad observation gate' }
        'Match and conflict OK'
    }
    Invoke-Check Knowledge 'Database schema, portal and nonempty PoB2 tree' {
        Invoke-LocalCommand $python @('-I','-B','-X','utf8','deploy/integration.py')
    }
    Invoke-Check Tools 'Independent Python and locked environment' {
        $base=Get-RequiredFile 'tools/runtime/python/python.exe'
        $envName=if (Test-Path tools/video-tools/whisper-env) {'all'} else {'poe'}
        Invoke-LocalCommand $base @('-I','-B','tools/setup/runtime.py','check','--env',$envName)
    }
    Invoke-Check Tools 'Special-character paths, Python isolation and runtime interpreter guard' {
        $base = Get-RequiredFile 'tools/runtime/python/python.exe'
        $runtimePy = Get-RequiredFile 'tools/setup/runtime.py'
        $specialName = "$([char]0x4E2D)$([char]0x6587) space ' #"
        Invoke-WithTemporaryDirectory {
            param($outer)
            $specialBase = Join-Path $outer $specialName
            $null = [IO.Directory]::CreateDirectory($specialBase)

            Invoke-WithTemporaryDirectory -BasePath $specialBase -Run {
                param($folder)
                $dataFile = Join-Path $folder 'probe.txt'
                $null = Invoke-LocalCommand $python @('-B', '-X', 'utf8', '-c', 'import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(''ok'', encoding=''utf-8'')', $dataFile)
                if ((Get-Content -LiteralPath $dataFile -Raw -Encoding UTF8) -ne 'ok') {
                    throw 'Python argv path write failed under special-character directory.'
                }

                if ($node) {
                    $modPath = Join-Path $folder 'mod.mjs'
                    [IO.File]::WriteAllText($modPath, "export const value = 'esm-ok';`n", $utf8)
                    $esmOut = Invoke-LocalCommand $node @('--input-type=module', '-e', 'import { pathToFileURL } from ''node:url''; const m = await import(pathToFileURL(process.argv[1]).href); console.log(m.value + '':'' + process.argv.slice(1).join(''|''));', $modPath)
                    if ($esmOut -ne "esm-ok:$modPath") {
                        throw "Node ESM pathToFileURL or argv check failed: $esmOut"
                    }
                    $runnerMjs = Join-Path $folder 'runner.mjs'
                    [IO.File]::WriteAllText($runnerMjs, "import { pathToFileURL } from 'node:url';`nconst m = await import(pathToFileURL(process.argv[2]).href);`nconsole.log(m.value);`n", $utf8)
                    $runnerOut = Invoke-LocalCommand $node @($runnerMjs, $modPath)
                    if ($runnerOut -ne 'esm-ok') {
                        throw "Node ESM script import failed under special-character directory: $runnerOut"
                    }
                    $nodeArgsOut = Invoke-LocalCommand $node @('-e', 'console.log(JSON.stringify(process.argv.slice(1)))', 'keep-arg')
                    if ($nodeArgsOut -ne '["keep-arg"]') {
                        throw "Non-Python executable arguments were unexpectedly altered: $nodeArgsOut"
                    }
                }

                $appDir = Join-Path $folder 'app'
                $poisonDir = Join-Path $folder 'poison'
                $null = [IO.Directory]::CreateDirectory($appDir)
                $null = [IO.Directory]::CreateDirectory($poisonDir)
                $poisonStartup = Join-Path $poisonDir 'startup.py'
                [IO.File]::WriteAllText($poisonStartup, "raise SystemExit('PYTHONSTARTUP_LEAK')`n", $utf8)
                [IO.File]::WriteAllText((Join-Path $poisonDir 'poison_mod.py'), "VALUE = 'bad'`n", $utf8)
                [IO.File]::WriteAllText((Join-Path $appDir 'sibling_helper.py'), "VALUE = 'sibling-ok'`n", $utf8)
                $probePy = Join-Path $appDir 'probe_iso.py'
                $probeCode = @'
import importlib.util, site, sys
import sibling_helper
assert sys.flags.ignore_environment == 1, sys.flags
assert sys.flags.no_user_site == 1, sys.flags
assert not site.ENABLE_USER_SITE, site.ENABLE_USER_SITE
assert sibling_helper.VALUE == 'sibling-ok'
assert importlib.util.find_spec('poison_mod') is None
print('PY_ISO_OK')
'@
                [IO.File]::WriteAllText($probePy, $probeCode, $utf8)

                $savedEnv = @{}
                $envKeys = @('PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP', 'PYTHONUSERBASE')
                foreach ($k in $envKeys) { $savedEnv[$k] = [Environment]::GetEnvironmentVariable($k, 'Process') }
                try {
                    [Environment]::SetEnvironmentVariable('PYTHONPATH', $poisonDir, 'Process')
                    [Environment]::SetEnvironmentVariable('PYTHONHOME', $poisonDir, 'Process')
                    [Environment]::SetEnvironmentVariable('PYTHONSTARTUP', $poisonStartup, 'Process')
                    [Environment]::SetEnvironmentVariable('PYTHONUSERBASE', $poisonDir, 'Process')
                    $null = Invoke-LocalCommand (Get-RequiredFile 'tools/poe-kit/pob-bridge/pob_bridge.cmd') @('--help')
                    $isoOut = Invoke-LocalCommand $python @('-B', '-X', 'utf8', $probePy)
                    if ($isoOut -ne 'PY_ISO_OK') {
                        throw "Python isolation/sibling-import check failed: $isoOut"
                    }
                } finally {
                    foreach ($k in $envKeys) { [Environment]::SetEnvironmentVariable($k, $savedEnv[$k], 'Process') }
                }

                $venvRej = Invoke-LocalCommand $python @('-I', '-B', $runtimePy, 'check', '--env', 'poe') 2
                if ($venvRej -notmatch 'install\.ps1') {
                    throw "Virtualenv invocation of runtime.py was not rejected as expected: $venvRej"
                }
            }
        }
        'Special-character paths (CJK/space/quote/#), Python -E -s isolation with sibling imports, non-Python argv integrity, and runtime.py base/venv guard verified.'
    } $python 'project Python'
    Invoke-Check Tools 'Browser resolver' {
        $null = Invoke-LocalCommand $node @('--test','deploy/test_browser.mjs')
        Invoke-LocalCommand $node @('tools/browser.mjs','--probe')
    }
    Invoke-Check Tools 'Real passive tree rendering' {
        $null=Invoke-LocalCommand (Get-RequiredFile 'tools/poe-kit/passive-solver/passive_solver.cmd') @('self-test','--with-render')
        Invoke-LocalCommand 'powershell.exe' @('-NoProfile','-NonInteractive','-File','deploy/test_render_exit.ps1')
        'PNG OK'
    }
} finally {
    foreach ($key in $priorPython.Keys) { [Environment]::SetEnvironmentVariable($key, $priorPython[$key], 'Process') }
    Pop-Location
}

$failed = @($checks | Where-Object status -eq 'FAIL').Count
$skipped = @($checks | Where-Object status -eq 'SKIP').Count
$passed = $checks.Count - $failed - $skipped
$exitCode = 0
if ($failed) { $exitCode = 1 }
elseif ($skipped) { $exitCode = 2 }
Write-Host "Scope $Scope - $passed passed, $failed failed, $skipped skipped."

if ($ReportPath) {
    $result = [ordered]@{
        timestamp_utc = [DateTime]::UtcNow.ToString('o')
        scope = $Scope
        passed = $passed
        failed = $failed
        skipped = $skipped
        checks = $checks.ToArray()
    }
    try {
        $report = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ReportPath)
        $staged = Join-Path ([IO.Path]::GetDirectoryName($report)) "gpt-workflow-report-$([guid]::NewGuid().ToString('N')).tmp"
        try {
            [IO.File]::WriteAllText($staged, (($result | ConvertTo-Json -Depth 6) + "`n"), $utf8)
            [IO.File]::Move($staged, $report)
        } finally {
            if ([IO.File]::Exists($staged)) { [IO.File]::Delete($staged) }
        }
        Write-Host "Report saved to $report"
    } catch {
        Write-Host "[FAIL] Report output - $($_.Exception.Message)"
        $exitCode = 1
    }
}
exit $exitCode
