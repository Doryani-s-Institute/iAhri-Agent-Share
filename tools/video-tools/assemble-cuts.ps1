param(
    [Parameter(Mandatory)] [string]$Source,
    [Parameter(Mandatory)] [string]$CutList,
    [Parameter(Mandatory)] [string]$OutputPath,
    [ValidateRange(0, 540)] [int]$MaskBottom = 0,
    [switch]$BodyOnly,
    [switch]$TimelineOnly,
    [string]$BumperDir = (Join-Path $PSScriptRoot '../../templates/video/standard-bumper'),
    [string]$MapPath
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'timeline.ps1')

$body = Get-MediaClip $Source 'body'
$body.mask_bottom = $MaskBottom
$removed = [Collections.Generic.List[object]]::new()
$keep = [Collections.Generic.List[object]]::new()
$cursor = 0L
$previousEnd = 0.0
$raw = Get-Content -LiteralPath $CutList -Raw -Encoding utf8
if (-not $raw.TrimStart().StartsWith('[')) { throw 'Cut list must be a JSON array' }
$cutDocument = ConvertFrom-Json -InputObject ('{"cuts":' + $raw + '}')
foreach ($cut in $cutDocument.cuts) {
    if ($null -eq $cut.start -or $null -eq $cut.end) { throw 'Each cut requires start and end times' }
    $start = [double]$cut.start
    $end = [double]$cut.end
    if ([double]::IsNaN($start) -or [double]::IsInfinity($start) -or
        [double]::IsNaN($end) -or [double]::IsInfinity($end) -or
        $start -lt $previousEnd -or $end -le $start) {
        throw "Invalid or overlapping source cut: $start -> $end"
    }
    $a = Get-TimelineFrame $start
    $b = Get-TimelineFrame $end
    if ($b -le $a -or $b -gt $body.frames) {
        throw "Source cut does not fit the frame timeline: $start -> $end"
    }
    if ($a -gt $cursor) { $keep.Add((New-TimelineRange $cursor $a)) }
    $range = New-TimelineRange $a $b
    $range.requested_start_seconds = $start
    $range.requested_end_seconds = $end
    $range.reason = $cut.reason
    $removed.Add($range)
    $cursor = $b
    $previousEnd = $end
}
if ($cursor -lt $body.frames) { $keep.Add((New-TimelineRange $cursor $body.frames)) }
if (-not $keep.Count) { throw 'The cut list removed all source frames' }
$body.keep = $keep.ToArray()
$body.removed = $removed.ToArray()

$clips = @($body)
if (-not $BodyOnly) {
    $introPath = Join-Path $BumperDir 'intro.mp4'
    $outroPath = Join-Path $BumperDir 'outro.mp4'
    if (-not (Test-Path -LiteralPath $introPath -PathType Leaf)) { throw "Missing bumper intro video: $introPath" }
    if (-not (Test-Path -LiteralPath $outroPath -PathType Leaf)) { throw "Missing bumper outro video: $outroPath" }
    $clips = @(
        (Get-WholeMediaClip $introPath 'intro')
        $body
        (Get-WholeMediaClip $outroPath 'outro')
    )
}
if ($TimelineOnly) {
    $outputFrame = 0L
    foreach ($clip in $clips) {
        foreach ($piece in $clip.keep) {
            $piece.output_start_frame = $outputFrame
            $outputFrame += ($piece.end_frame - $piece.start_frame)
            $piece.output_end_frame = $outputFrame
        }
    }
    $mapTarget = if ($MapPath) { $MapPath } else { [IO.Path]::ChangeExtension($OutputPath, '.timeline.json') }
    $mapAbs = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($mapTarget)
    $parentDir = Split-Path -Parent $mapAbs
    if ($parentDir -and -not (Test-Path -LiteralPath $parentDir)) { New-Item -ItemType Directory -Path $parentDir -Force | Out-Null }
    $document = [ordered]@{
        schema_version = 1
        fps = $timelineFps
        sample_rate = $timelineSampleRate
        output_frames = $outputFrame
        output_duration_seconds = $outputFrame / [double]$timelineFps
        clips = @($clips)
    }
    [IO.File]::WriteAllText($mapAbs, ($document | ConvertTo-Json -Depth 8) + "`n")
    Write-Output $mapAbs
    return
}
Write-TimelineVideo $clips $OutputPath $MapPath
