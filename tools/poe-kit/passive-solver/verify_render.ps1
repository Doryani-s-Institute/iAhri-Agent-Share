# Called by passive_solver.cmd. Propagate both native process errors and bad artifacts.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$raw = & $env:CLI_EXE self-test
$code = $LASTEXITCODE
$raw
if ($code -ne 0) { exit $code }
$sample = ($raw -join [Environment]::NewLine) | ConvertFrom-Json
if ($sample.ok -isnot [bool] -or !$sample.ok -or !$sample.sample_poe2j2) {
    throw 'No valid sample plan from passive solver'
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("poe2-selftest-" + [guid]::NewGuid() + '.png')
try {
    $output = & $env:NODE_EXE $env:RENDER_MJS --code $sample.sample_poe2j2 --no-jewels --size 1920 --out $tmp
    $code = $LASTEXITCODE
    $output
    if ($code -ne 0) { exit $code }
    $report = ($output -join [Environment]::NewLine) | ConvertFrom-Json
    if ($report.ok -isnot [bool] -or !$report.ok -or !$report.hd_png) {
        throw 'Renderer did not report a successful PNG export'
    }
    $bytes = [IO.File]::ReadAllBytes($tmp)
    if ($bytes.Length -lt 45 -or $bytes.Length -ne $report.hd_png.bytes -or
        [BitConverter]::ToString($bytes,0,16) -ne '89-50-4E-47-0D-0A-1A-0A-00-00-00-0D-49-48-44-52' -or
        [BitConverter]::ToString($bytes,$bytes.Length-12) -ne '00-00-00-00-49-45-4E-44-AE-42-60-82') {
        throw 'Invalid or incomplete PNG export'
    }
    Add-Type -AssemblyName System.Drawing
    $image = [Drawing.Image]::FromFile($tmp)
    try {
        if ($image.Width -ne $report.hd_png.width -or $image.Height -ne $report.hd_png.height) {
            throw 'PNG dimensions do not match renderer report'
        }
    } finally { $image.Dispose() }
} finally {
    if (Test-Path -LiteralPath $tmp -PathType Leaf) { Remove-Item -LiteralPath $tmp -Force }
}
