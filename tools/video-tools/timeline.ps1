$timelineBin = Join-Path $PSScriptRoot 'ffmpeg/bin'
$timelineFfmpeg = Join-Path $timelineBin 'ffmpeg.exe'
$timelineFfprobe = Join-Path $timelineBin 'ffprobe.exe'
$timelineCulture = [Globalization.CultureInfo]::InvariantCulture
$timelineFps = 30
$timelineSampleRate = 48000
$timelineSamplesPerFrame = 1600

function ConvertTo-TimelineNumber([double]$Value) {
    $Value.ToString('0.000000000', $timelineCulture)
}

function Get-TimelineFrame([double]$Seconds) {
    [long][Math]::Round($Seconds * $timelineFps, [MidpointRounding]::AwayFromZero)
}

function Get-MediaClip([string]$Path, [string]$Role) {
    $fullPath = (Resolve-Path -LiteralPath $Path).Path
    $probe = & $timelineFfprobe -v error -show_entries 'stream=index,codec_type,start_time,duration:stream_tags=DURATION' -of json $fullPath
    if ($LASTEXITCODE) { throw "Could not probe: $fullPath" }
    $tracks = ($probe | ConvertFrom-Json).streams
    $picture = $tracks | Where-Object codec_type -eq video | Select-Object -First 1
    $sound = $tracks | Where-Object codec_type -eq audio | Select-Object -First 1
    if ($null -eq $picture) { throw "Missing video stream: $fullPath" }

    $videoStart = 0.0
    if ($picture.start_time -match '^-?\d+(\.\d+)?$') {
        $videoStart = [double]::Parse($picture.start_time, $timelineCulture)
    }
    $duration = 0.0
    if ($picture.duration -match '^\d+(\.\d+)?$') {
        $duration = [double]::Parse($picture.duration, $timelineCulture)
    } elseif ($picture.tags.DURATION -match '^(\d+):(\d{2}):(\d{2}(?:\.\d+)?)$') {
        $duration = 3600 * [double]$Matches[1] + 60 * [double]$Matches[2] + [double]$Matches[3] - $videoStart
    }
    if ($duration -le 0) {
        # Container duration can include a longer audio track. Read video packet ends instead.
        $lastPacketEnd = $videoStart
        & $timelineFfprobe -v error -select_streams v:0 -show_entries 'packet=pts_time,duration_time' -of csv=p=0 $fullPath |
            ForEach-Object {
                if ($_ -match '^(-?\d+(?:\.\d+)?),(\d+(?:\.\d+)?|N/A)') {
                    $packetDuration = 1.0 / $timelineFps
                    if ($Matches[2] -ne 'N/A') { $packetDuration = [double]$Matches[2] }
                    $lastPacketEnd = [Math]::Max($lastPacketEnd, [double]$Matches[1] + $packetDuration)
                }
            }
        if ($LASTEXITCODE) { throw "Could not read video packet timestamps: $fullPath" }
        $duration = $lastPacketEnd - $videoStart
    }
    $frames = Get-TimelineFrame $duration
    if ($frames -lt 1 -and $duration -gt 0) { $frames = 1 }
    if ($frames -lt 1) { throw "Missing video duration: $fullPath" }
    $audioStart = $null
    if ($null -ne $sound -and $sound.start_time -match '^-?\d+(\.\d+)?$') {
        $audioStart = [double]::Parse($sound.start_time, $timelineCulture)
    }

    [ordered]@{
        path = $fullPath
        role = $Role
        frames = $frames
        video_start_seconds = $videoStart
        audio_start_seconds = $audioStart
        has_audio = $null -ne $sound
    }
}

function New-TimelineRange([long]$Start, [long]$End) {
    [ordered]@{ start_frame = $Start; end_frame = $End }
}

function Write-TimelineVideo($Clips, [string]$OutputPath, [string]$MapPath) {
    $output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
    if (-not $MapPath) { $MapPath = [IO.Path]::ChangeExtension($output, '.timeline.json') }
    $map = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($MapPath)
    foreach ($path in @($output, $map)) {
        if (Test-Path -LiteralPath $path) { throw "Output already exists: $path" }
    }
    if ($output -eq $map) { throw 'Video and timeline map paths must differ' }

    $inputs = [Collections.Generic.List[string]]::new()
    $filters = [Collections.Generic.List[string]]::new()
    $join = [Text.StringBuilder]::new()
    $outputFrame = 0L
    $segmentCount = 0
    for ($i = 0; $i -lt $Clips.Count; $i++) {
        $clip = $Clips[$i]
        $inputs.Add('-i')
        $inputs.Add($clip.path)
        $mask = ''
        if ($clip.mask_bottom) {
            $pixels = $clip.mask_bottom
            $mask = ",drawbox=x=0:y=ih-${pixels}:w=iw:h=${pixels}:color=0x17191E:t=fill"
        }
        $filters.Add("[${i}:v:0]setpts=PTS-STARTPTS,fps=fps=${timelineFps}:start_time=0,tpad=stop=-1:stop_mode=clone,trim=end_frame=$($clip.frames),scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p${mask}[picture$i]")
        $clipSamples = $clip.frames * $timelineSamplesPerFrame
        if ($clip.has_audio) {
            $videoStart = ConvertTo-TimelineNumber $clip.video_start_seconds
            $filters.Add("[${i}:a:0]asetpts=PTS-($videoStart)/TB,aresample=${timelineSampleRate}:async=1000:first_pts=0,aformat=channel_layouts=stereo,apad=whole_len=$clipSamples,atrim=end_sample=$clipSamples[sound$i]")
        } else {
            $filters.Add("anullsrc=r=${timelineSampleRate}:cl=stereo,atrim=end_sample=$clipSamples[sound$i]")
        }

        $count = $clip.keep.Count
        $pictures = (0..($count - 1) | ForEach-Object {"[vp_${i}_$_]"}) -join ''
        $sounds = (0..($count - 1) | ForEach-Object {"[ap_${i}_$_]"}) -join ''
        $filters.Add("[picture$i]split=$count$pictures")
        $filters.Add("[sound$i]asplit=$count$sounds")
        for ($j = 0; $j -lt $count; $j++) {
            $piece = $clip.keep[$j]
            $a = $piece.start_frame
            $b = $piece.end_frame
            $piece.output_start_frame = $outputFrame
            $outputFrame += $b - $a
            $piece.output_end_frame = $outputFrame
            $label = "${i}_$j"
            $filters.Add("[vp_$label]trim=start_frame=${a}:end_frame=$b,setpts=PTS-STARTPTS[v_$label]")
            $audioFilter = "[ap_$label]atrim=start_sample=$($a*$timelineSamplesPerFrame):end_sample=$($b*$timelineSamplesPerFrame),asetpts=N/SR/TB"
            if ($clip.removed.Count) {
                $fadeDuration = [Math]::Min(0.005, ($b - $a) / (4.0 * $timelineFps))
                $fade = ConvertTo-TimelineNumber $fadeDuration
                if ($a -gt 0) { $audioFilter += ",afade=t=in:d=$fade" }
                if ($b -lt $clip.frames) {
                    $fadeOut = ConvertTo-TimelineNumber (($b - $a) / $timelineFps - $fadeDuration)
                    $audioFilter += ",afade=t=out:st=${fadeOut}:d=$fade"
                }
            }
            $filters.Add("$audioFilter[a_$label]")
            [void]$join.Append("[v_$label][a_$label]")
            $segmentCount++
        }
    }
    $filters.Add($join.ToString() + "concat=n=${segmentCount}:v=1:a=1[joinedv][joineda]")
    $filters.Add("[joinedv]settb=1/${timelineFps},setpts=N[v]")
    $filters.Add('[joineda]asetpts=N/SR/TB[a]')

    $document = [ordered]@{
        schema_version = 1
        fps = $timelineFps
        sample_rate = $timelineSampleRate
        output_frames = $outputFrame
        output_duration_seconds = $outputFrame / [double]$timelineFps
        clips = @($Clips)
    }
    $temporaryId = [guid]::NewGuid()
    $pendingVideo = Join-Path (Split-Path $output) ".editing-$temporaryId.mp4"
    $pendingMap = Join-Path (Split-Path $map) ".timeline-$temporaryId.json"
    try {
        [IO.File]::WriteAllText($pendingMap, ($document | ConvertTo-Json -Depth 8) + "`n")
        & $timelineFfmpeg -hide_banner -v warning -nostdin -copyts @inputs -filter_complex_threads 2 -filter_complex ($filters -join ';') -map '[v]' -map '[a]' -r $timelineFps -fps_mode cfr -c:v libx264 -threads 8 -preset fast -crf 17 -pix_fmt yuv420p -c:a aac -ar $timelineSampleRate -ac 2 -b:a 192k -movflags +faststart $pendingVideo
        if ($LASTEXITCODE) { throw 'FFmpeg assembly failed' }
        $actual = & $timelineFfprobe -v error -select_streams v:0 -show_entries stream=nb_frames -of csv=p=0 $pendingVideo
        if ($LASTEXITCODE -or $actual -notmatch '^\d+$' -or [long]$actual -ne $outputFrame) {
            throw "Output video frame count was $actual; expected $outputFrame"
        }
        [IO.File]::Move($pendingMap, $map)
        try {
            [IO.File]::Move($pendingVideo, $output)
        } catch {
            Remove-Item -LiteralPath $map
            throw
        }
    } finally {
        foreach ($pending in @($pendingVideo, $pendingMap)) {
            if (Test-Path -LiteralPath $pending) { Remove-Item -LiteralPath $pending }
        }
    }
}

function Get-WholeMediaClip([string]$Path, [string]$Role) {
    $clip = Get-MediaClip $Path $Role
    $clip.removed = @()
    $clip.keep = @((New-TimelineRange 0 $clip.frames))
    $clip
}
