# Exercise the installed CLI. Simulate only the renderer, without launching a browser.
$ErrorActionPreference = 'Stop'
$solver = Join-Path (Split-Path $PSScriptRoot) 'tools/poe-kit/passive-solver/passive_solver.cmd'
$dir = Join-Path ([IO.Path]::GetTempPath()) ('render-test-' + [guid]::NewGuid())
$oldOptions = $env:NODE_OPTIONS
try {
    $null = New-Item -ItemType Directory -Path $dir
    $hook = Join-Path $dir 'simulate.cjs'
    $env:NODE_OPTIONS = '--require="' + $hook.Replace('\','/') + '"'
    foreach ($scenario in @(
        @{ script = 'process.exit(27)'; expected = 27 },
        @{ script = 'console.log(JSON.stringify({ok:false})); process.exit(0)'; expected = 1 },
        @{ script = 'console.log(JSON.stringify({ok:true,hd_png:{bytes:1}})); process.exit(0)'; expected = 1 }
    )) {
        [IO.File]::WriteAllText($hook, $scenario.script)
        $ErrorActionPreference = 'Continue'
        $null = & $solver self-test --with-render 2>&1
        $result = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if ($result -ne $scenario.expected) { throw "Render failure was lost. Exit $result" }
    }
    'Render failure, invalid JSON result and missing PNG checks OK'
} finally {
    $env:NODE_OPTIONS = $oldOptions
    if (Test-Path -LiteralPath $hook) { Remove-Item -LiteralPath $hook -Force }
    if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir }
}
exit 0
