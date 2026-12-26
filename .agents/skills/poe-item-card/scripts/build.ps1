# Scout a work dir, render frames with Playwright, encode with FFmpeg.
# ASCII only: Windows PowerShell 5.1 reads .ps1 as ANSI, Chinese would break parsing.
param(
  [string]$WorkDir = '.',
  [string]$Data = '',
  [double]$Duration = 10,
  [int]$Fps = 30,
  [string]$Out = '',
  [double]$StillAt = -1,
  [string]$FFmpeg = '',
  [string]$Playwright = '',
  [switch]$ForceScaffold,
  [switch]$ForceOutput
)

$ErrorActionPreference = 'Stop'
$skill = Split-Path -Parent $PSScriptRoot
$root = (Resolve-Path $WorkDir).Path
if ($Fps -lt 1 -or [math]::Round($Duration * $Fps) -lt 1) { throw 'Duration and Fps must produce at least one frame.' }
if ($Data -and !(Test-Path -LiteralPath $Data -PathType Leaf)) { throw "Input data file not found: $Data" }
if (-not $Out) { $Out = Join-Path $root 'out\card.mp4' }
$Out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)
if (!$ForceOutput -and (Test-Path -LiteralPath $Out)) { throw "Output already exists: $Out. Use -ForceOutput to replace it." }

function Find-Up([string]$start, [string]$rel) {
  $d = Get-Item $start
  while ($d) {
    $p = Join-Path $d.FullName $rel
    if (Test-Path $p) { return $p }
    $d = $d.Parent
  }
  return $null
}

# --- depends on: playwright-core + a Chrome install + an ffmpeg binary -------------
$pw = if ($Playwright) { (Resolve-Path -LiteralPath $Playwright).Path } else { Find-Up $root 'node_modules\playwright-core' }
if (-not $pw) { $pw = Find-Up $skill 'tools\video-tools\node_modules\playwright-core' }
if (-not $pw) { $pw = Find-Up $root 'video-tools\node_modules\playwright-core' }
if (-not $pw) {
  throw "playwright-core not found above $root. Run in the project: pnpm add playwright-core @ffmpeg-installer/win32-x64"
}
$encoder = if ($FFmpeg) { (Resolve-Path -LiteralPath $FFmpeg).Path } else { Find-Up $root 'node_modules\@ffmpeg-installer\win32-x64\ffmpeg.exe' }
if (-not $encoder) { $encoder = Find-Up $skill 'tools\video-tools\ffmpeg\bin\ffmpeg.exe' }
if (-not $encoder) { $encoder = Find-Up $root 'video-tools\ffmpeg\bin\ffmpeg.exe' }
if (-not $encoder) { $encoder = (Get-Command ffmpeg -CommandType Application -ErrorAction SilentlyContinue).Source | Select-Object -First 1 }
if (-not $encoder) {
  throw "ffmpeg not found above $root. Run in the project: pnpm add @ffmpeg-installer/win32-x64"
}

$node = Find-Up $skill 'tools\runtime\node\node.exe'
if (-not $node -and -not (Find-Up $skill 'tools\setup\runtime.py')) {
  $node = (Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
}
if (-not $node) { throw 'Missing project Node.js runtime or standalone node.exe' }

# --- scaffold once, then the project owns its files --------------------------------
$cardDir = Join-Path $root 'cards'
$dataDir = Join-Path $root 'data'
$assetDir = Join-Path $root 'assets'
foreach ($d in @($cardDir, $dataDir, $assetDir)) { if (-not (Test-Path $d)) { New-Item -ItemType Directory -Force -Path $d | Out-Null } }

$card = Join-Path $cardDir 'item-card.html'
if ((-not (Test-Path $card)) -or $ForceScaffold) {
  Copy-Item (Join-Path $skill 'assets\item-card.html') $card -Force
  Write-Host "scaffolded: $card"
}

$icon = Join-Path $assetDir 'wanderlust.png'
if (-not (Test-Path $icon)) { Copy-Item (Join-Path $skill 'assets\wanderlust.png') $icon -Force }

if (-not $Data) { $Data = Join-Path $dataDir 'item.json' }
if (-not (Test-Path $Data)) {
  Copy-Item (Join-Path $skill 'assets\item.json') $Data -Force
  Write-Host "scaffolded sample data: $Data"
}
$Data = (Resolve-Path $Data).Path

$outDir = Split-Path -Parent $Out
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
$outputDirectory = (Resolve-Path -LiteralPath $outDir).Path
$scratch = Join-Path $outputDirectory ('.item-card-' + [guid]::NewGuid())
$null = New-Item -ItemType Directory -Path $scratch
try {
  $framesDir = Join-Path $scratch 'frames'
  $encoded = Join-Path $scratch ('card' + [IO.Path]::GetExtension($Out))
  $invariant = [Globalization.CultureInfo]::InvariantCulture
  Write-Host "[1/2] rendering $Duration s @ $Fps fps ..."
  & $node (Join-Path $PSScriptRoot 'render.mjs') --playwright $pw --page $card --data $Data --duration ($Duration.ToString($invariant)) --fps $Fps --frames $framesDir
  if ($LASTEXITCODE -ne 0) { throw 'render failed' }

  Write-Host '[2/2] encoding ...'
  & $encoder -hide_banner -loglevel error -n -framerate $Fps -i (Join-Path $framesDir 'f%04d.png') `
    -c:v libx264 -preset slow -crf 17 -pix_fmt yuv420p -movflags +faststart $encoded
  if ($LASTEXITCODE -ne 0) { throw 'encode failed' }

  if ($StillAt -lt 0) { $StillAt = [math]::Round($Duration * 0.53, 2) }
  $total = [math]::Floor($Duration * $Fps + 0.5)
  $idx = [int][math]::Min($total - 1, [math]::Floor($StillAt * $Fps))
  $stillName = 'still-{0}-{1:0.0}s.png' -f (Get-Date -Format 'yyyyMMdd-HHmmss-fffffff'), $StillAt
  $stillPath = Join-Path $outputDirectory $stillName
  Move-Item -LiteralPath $encoded -Destination $Out -Force:$ForceOutput
  Copy-Item -LiteralPath (Join-Path $framesDir ('f{0:d4}.png' -f ($idx + 1))) -Destination $stillPath
  Write-Host "done: $Out"
  Write-Host "still: $stillPath"
} finally {
  $resolvedScratch = (Resolve-Path -LiteralPath $scratch).Path
  if ((Split-Path -Parent $resolvedScratch) -eq $outputDirectory -and (Split-Path -Leaf $resolvedScratch) -match '^\.item-card-[a-f0-9-]{36}$') {
    Remove-Item -LiteralPath $resolvedScratch -Recurse -Force
  }
}
