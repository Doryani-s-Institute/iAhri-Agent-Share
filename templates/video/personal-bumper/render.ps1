[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$AvatarPath,
    [string]$DisplayName = 'Creator',
    [string]$OutputDirectory = $PSScriptRoot,
    [string]$FfmpegPath = '',
    [string]$TitleFontPath = '',
    [string]$SymbolFontPath = '',
    [string[]]$FontDirectories = @()
)
$ErrorActionPreference = 'Stop'

function Resolve-ExistingFile {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Label
    )
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "$Label not found: $Path"
    }
    return (Resolve-Path -LiteralPath $Path).ProviderPath
}

function Resolve-FfmpegExecutable {
    param([string]$ExplicitPath)
    if ($ExplicitPath) {
        return (Resolve-ExistingFile -Path $ExplicitPath -Label 'Specified ffmpeg executable')
    }

    $bundled = Join-Path $PSScriptRoot '../../../tools/video-tools/ffmpeg/bin/ffmpeg.exe'
    if (Test-Path -LiteralPath $bundled -PathType Leaf) {
        return (Resolve-Path -LiteralPath $bundled).ProviderPath
    }

    $cmd = Get-Command -Name 'ffmpeg' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source) {
        return $cmd.Source
    }

    throw "ffmpeg executable not found at '$bundled' or on PATH. Install ffmpeg or pass -FfmpegPath."
}

function Get-DefaultFontDirectories {
    $dirs = New-Object System.Collections.Generic.List[string]
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    $candidates = @()
    try {
        $sysFonts = [Environment]::GetFolderPath('Fonts')
        if ($sysFonts) { $candidates += $sysFonts }
    }
    catch {}
    if ($env:WINDIR) {
        $candidates += (Join-Path $env:WINDIR 'Fonts')
    }
    if ($env:LOCALAPPDATA) {
        $candidates += (Join-Path $env:LOCALAPPDATA 'Microsoft\Windows\Fonts')
    }

    foreach ($dir in $candidates) {
        if ($dir -and (Test-Path -LiteralPath $dir -PathType Container)) {
            $resolved = (Resolve-Path -LiteralPath $dir).ProviderPath
            if ($seen.Add($resolved)) {
                $dirs.Add($resolved)
            }
        }
    }
    return ,([string[]]$dirs.ToArray())
}

function Find-FontInDirectories {
    param(
        [string[]]$Directories,
        [string[]]$PreferredFileNames,
        [switch]$AllowAnyFont
    )
    foreach ($fileName in $PreferredFileNames) {
        foreach ($dir in $Directories) {
            if (-not $dir -or -not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
            $candidate = Join-Path $dir $fileName
            if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                return (Resolve-Path -LiteralPath $candidate).ProviderPath
            }
        }
    }
    if ($AllowAnyFont) {
        foreach ($dir in $Directories) {
            if (-not $dir -or -not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
            $any = Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Extension -match '^\.(ttf|otf|ttc)$' } |
                Sort-Object -Property Name |
                Select-Object -First 1
            if ($any) {
                return $any.FullName
            }
        }
    }
    return $null
}

function ConvertTo-FfmpegFilterPath {
    param([Parameter(Mandatory)][string]$Path)
    $normalized = $Path.Replace('\', '/')
    $escaped = $normalized.Replace(':', '\:').Replace('=', '\=').Replace("'", "'\\\''")
    return "'$escaped'"
}

# Resolve all input, output, tool, and font paths before changing directory
$resolvedAvatar = Resolve-ExistingFile -Path $AvatarPath -Label 'Avatar file'
$resolvedFfmpeg = Resolve-FfmpegExecutable -ExplicitPath $FfmpegPath

$resolvedOutputTarget = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
New-Item -ItemType Directory -Force -Path $resolvedOutputTarget | Out-Null
$OutputDirectory = (Resolve-Path -LiteralPath $resolvedOutputTarget).ProviderPath

if ($PSBoundParameters.ContainsKey('FontDirectories')) {
    $searchFontDirsList = New-Object System.Collections.Generic.List[string]
    foreach ($dir in $FontDirectories) {
        if ($dir -and (Test-Path -LiteralPath $dir -PathType Container)) {
            $searchFontDirsList.Add((Resolve-Path -LiteralPath $dir).ProviderPath)
        }
    }
    $searchFontDirs = [string[]]$searchFontDirsList.ToArray()
}
else {
    $searchFontDirs = Get-DefaultFontDirectories
}

if ($TitleFontPath) {
    $resolvedTitleFont = Resolve-ExistingFile -Path $TitleFontPath -Label 'Specified title font'
}
else {
    $resolvedTitleFont = Find-FontInDirectories -Directories $searchFontDirs -PreferredFileNames @(
        'Gabriola.ttf',
        'georgia.ttf',
        'times.ttf',
        'pala.ttf',
        'cambria.ttc',
        'calibri.ttf',
        'segoeui.ttf',
        'arial.ttf',
        'tahoma.ttf',
        'msyh.ttc',
        'simhei.ttf'
    ) -AllowAnyFont
    if (-not $resolvedTitleFont) {
        throw 'No usable title font found (checked Gabriola.ttf and fallbacks). Install a TrueType/OpenType font or pass -TitleFontPath.'
    }
    if ([IO.Path]::GetFileName($resolvedTitleFont) -ine 'Gabriola.ttf') {
        Write-Warning "Primary title font 'Gabriola.ttf' was not found; falling back to '$resolvedTitleFont'."
    }
}

if ($SymbolFontPath) {
    $resolvedSymbolFont = Resolve-ExistingFile -Path $SymbolFontPath -Label 'Specified symbol font'
}
else {
    $resolvedSymbolFont = Find-FontInDirectories -Directories $searchFontDirs -PreferredFileNames @(
        'seguisym.ttf',
        'segoeui.ttf',
        'arial.ttf',
        'tahoma.ttf',
        'calibri.ttf',
        'msyh.ttc',
        'simsun.ttc',
        'DejaVuSans.ttf'
    )
    if (-not $resolvedSymbolFont) {
        Write-Warning "Symbol font 'seguisym.ttf' and symbol-capable fallbacks were not found; using geometric divider accents instead."
    }
    elseif ([IO.Path]::GetFileName($resolvedSymbolFont) -ine 'seguisym.ttf') {
        Write-Warning "Primary symbol font 'seguisym.ttf' was not found; falling back to '$resolvedSymbolFont'."
    }
}

$card = Join-Path $OutputDirectory 'title-card.png'
$intro = Join-Path $OutputDirectory 'intro.mp4'
$outro = Join-Path $OutputDirectory 'outro.mp4'

$diamond = [char]0x25C6
$titleFontArg = ConvertTo-FfmpegFilterPath -Path $resolvedTitleFont
$ornamentFilters = if ($resolvedSymbolFont) {
    $symbolFontArg = ConvertTo-FfmpegFilterPath -Path $resolvedSymbolFont
    "drawtext=fontfile=${symbolFontArg}:text='${diamond}':fontsize=17:fontcolor=0x8C7158:x=748-tw/2:y=727-th/2,drawtext=fontfile=${symbolFontArg}:text='${diamond}':fontsize=17:fontcolor=0x8C7158:x=1172-tw/2:y=727-th/2,"
}
else {
    'drawbox=x=744:y=723:w=8:h=8:color=0x8C7158:t=fill,drawbox=x=1168:y=723:w=8:h=8:color=0x8C7158:t=fill,'
}

$tempDir = Join-Path ([IO.Path]::GetTempPath()) ('personal-bumper-' + [guid]::NewGuid().ToString('N'))
$pushed = $false
try {
    New-Item -ItemType Directory -Force -Path $tempDir | Out-Null
    $utf8NoBom = New-Object System.Text.UTF8Encoding $false
    [IO.File]::WriteAllText((Join-Path $tempDir 'title.txt'), $DisplayName, $utf8NoBom)

    Push-Location -LiteralPath $tempDir
    $pushed = $true

    $compose = @"
[0:v]format=rgba,geq=r='237+8*(1-hypot(X-960,Y-510)/1110)':g='234+8*(1-hypot(X-960,Y-510)/1110)':b='227+8*(1-hypot(X-960,Y-510)/1110)'[paper];
[1:v]crop='min(iw,ih)':'min(iw,ih)',scale=346:346:flags=lanczos,format=rgba,pad=352:352:3:3,geq=r='if(lt(hypot(X-175.5,Y-175.5),172.5),r(X,Y),49)':g='if(lt(hypot(X-175.5,Y-175.5),172.5),g(X,Y),44)':b='if(lt(hypot(X-175.5,Y-175.5),172.5),b(X,Y),41)':a='255*clip(176-hypot(X-175.5,Y-175.5),0,1)'[avatar];
[paper][avatar]overlay=x=784:y=262:format=rgb,
drawbox=x=506:y=724:w=228:h=1:color=0x76624F:t=fill,drawbox=x=1186:y=724:w=228:h=1:color=0x76624F:t=fill,
drawbox=x=552:y=730:w=182:h=1:color=0xAD967D:t=fill,drawbox=x=1186:y=730:w=182:h=1:color=0xAD967D:t=fill,
${ornamentFilters}
drawtext=fontfile=${titleFontArg}:textfile=title.txt:expansion=none:fontsize=124:fontcolor=0x302A26:x=(w-tw)/2:y=724-th/2,format=rgb24[out]
"@ -replace '\r?\n',''

    $titleArgs = @(
        '-v', 'error', '-y',
        '-f', 'lavfi', '-i', 'color=s=1920x1080:r=30',
        '-i', $resolvedAvatar,
        '-filter_complex', $compose,
        '-map', '[out]',
        '-frames:v', '1',
        '-update', '1',
        $card
    )
    $global:LASTEXITCODE = 0
    & $resolvedFfmpeg @titleArgs
    if ($LASTEXITCODE -ne 0) { throw 'Title card rendering failed' }
}
finally {
    if ($pushed) { Pop-Location }
    if (Test-Path -LiteralPath $tempDir) {
        Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

$encode = @('-c:v','libx264','-threads','4','-preset','fast','-crf','17','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ar','48000','-ac','2','-movflags','+faststart')

$introArgs = @(
    '-v', 'error', '-y',
    '-loop', '1', '-framerate', '30', '-i', $card,
    '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo',
    '-vf', 'fade=t=in:st=0:d=0.57,fade=t=out:st=2.67:d=0.23',
    '-t', '3'
) + $encode + @($intro)
$global:LASTEXITCODE = 0
& $resolvedFfmpeg @introArgs
if ($LASTEXITCODE -ne 0) { throw 'Intro rendering failed' }

$crt = @"
[0:v]format=yuv420p[black];
[1:v]scale=w='if(lt(t,1.73),1920,max(2,2*trunc(960*(1-clip((t-1.73)/0.30,0,1)))))':h='if(lt(t,1.36),1080,max(4,2*trunc(540*pow(1-clip((t-1.36)/0.40,0,1),3))))':eval=frame[screen];
[black][screen]overlay=x='(main_w-overlay_w)/2':y='(main_h-overlay_h)/2':enable='lt(t,2.033)',drawbox=x=945:y=535:w=30:h=10:color=0xe8f7ff:t=fill:enable='between(t,2.033,2.065)',drawbox=x=957:y=537:w=6:h=6:color=white:t=fill:enable='between(t,2.066,2.101)'[out]
"@ -replace '\r?\n',''
$sound = 'anoisesrc=color=white:amplitude=1:sample_rate=48000:seed=19,highpass=f=320,lowpass=f=6500,aeval=val(0)*(if(between(t\,1.36\,1.42)\,0.48*exp(-87*(t-1.36))\,0)+if(between(t\,1.425\,1.49)\,0.37*exp(-75*(t-1.425))\,0))+if(between(t\,1.36\,1.42)\,0.10*exp(-100*(t-1.36))*sin(2*PI*460*(t-1.36))\,0)'

$outroArgs = @(
    '-v', 'error', '-y',
    '-filter_complex_threads', '2',
    '-f', 'lavfi', '-i', 'color=c=black:s=1920x1080:r=30',
    '-loop', '1', '-framerate', '30', '-i', $card,
    '-f', 'lavfi', '-i', $sound,
    '-filter_complex', $crt,
    '-map', '[out]',
    '-map', '2:a',
    '-t', '2.5'
) + $encode + @($outro)
$global:LASTEXITCODE = 0
& $resolvedFfmpeg @outroArgs
if ($LASTEXITCODE -ne 0) { throw 'Outro rendering failed' }
