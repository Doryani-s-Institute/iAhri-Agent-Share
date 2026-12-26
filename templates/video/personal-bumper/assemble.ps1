param(
    [Parameter(Mandatory)] [string[]]$Body,
    [Parameter(Mandatory)] [string]$OutputPath,
    [string]$MapPath
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../../../tools/video-tools/timeline.ps1')

$clips = @(
    (Get-WholeMediaClip (Join-Path $PSScriptRoot 'intro.mp4') 'intro')
    foreach ($path in $Body) { Get-WholeMediaClip $path 'body' }
    (Get-WholeMediaClip (Join-Path $PSScriptRoot 'outro.mp4') 'outro')
)
Write-TimelineVideo $clips $OutputPath $MapPath
