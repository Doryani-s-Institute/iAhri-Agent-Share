#Requires -Version 5.1
[CmdletBinding()]
param(
  [string]$Cache,
  [string]$Wheelhouse, [string]$VideoWheelhouse, [string]$Foundry,
  [switch]$Offline, [switch]$Video, [switch]$EquipmentDesktop,
  [switch]$PassiveDesktop, [switch]$GitHubCLI, [switch]$MyGo, [switch]$Knowledge,
  [switch]$Wiki, [switch]$SkipStarter, [switch]$Icons, [switch]$PassiveOnly, [switch]$PrepareOnly
)
$ErrorActionPreference = 'Stop'
if (!$env:windir -or !$env:PROCESSOR_ARCHITECTURE.StartsWith('AMD64')) { throw 'Windows x64 required' }
if (-not $Cache) { $Cache = Join-Path $PSScriptRoot '.local/cache' }
$Cache = [IO.Path]::GetFullPath($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Cache))
$runtime = Join-Path $PSScriptRoot 'tools/runtime/python'
$python = Join-Path $runtime 'python.exe'
$setup = Join-Path $PSScriptRoot 'tools/setup/runtime.py'
if (!(Test-Path -LiteralPath $python)) {
    $pin = (Get-Content (Join-Path $PSScriptRoot 'deploy/pins.json') -Encoding UTF8 -Raw | ConvertFrom-Json).python
    New-Item -ItemType Directory -Force -Path $Cache | Out-Null
    $archive = Join-Path $Cache $pin[1]
    if (!(Test-Path -LiteralPath $archive)) {
        if ($Offline) { throw 'Python not present in cache' }
        $part = Join-Path $Cache ([guid]::NewGuid().ToString()+'.part')
        try {
            Write-Host 'Downloading project Python (HTTPS)...'
            & "$env:windir\System32\curl.exe" -q --proto '=https' --proto-redir '=https' --connect-timeout 30 --speed-limit 8192 --speed-time 90 --max-time 900 --retry 2 --retry-max-time 240 -fLsS -o $part $pin[0]
            if ($LASTEXITCODE) { throw "Python download failed (curl $LASTEXITCODE). Check GitHub connectivity or HTTPS proxy, then rerun install.ps1." }
            if ((Get-FileHash -LiteralPath $part).Hash -ne $pin[1]) { throw 'Python checksum mismatch' }
            Rename-Item -LiteralPath $part -NewName $pin[1]
        } finally {
            if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force }
        }
    }
    if ((Get-FileHash -LiteralPath $archive).Hash -ne $pin[1]) { throw 'Python cache mismatch' }
    $stage = Join-Path $PSScriptRoot ('.local/bootstrap-'+[guid]::NewGuid().ToString())
    New-Item -ItemType Directory -Path $stage | Out-Null
    & "$env:windir\System32\tar.exe" -xf $archive -C $stage
    if ($LASTEXITCODE) { throw 'Python extraction failed' }
    & (Join-Path $stage 'python/python.exe') -I -B $setup provision
    if ($LASTEXITCODE) { throw 'Python bootstrap failed' }
}
if ($PrepareOnly) { return }
$opts = @('--cache',$Cache)
foreach ($item in 'Offline','Video','EquipmentDesktop','PassiveDesktop','GitHubCLI','MyGo','Knowledge','Wiki','SkipStarter','Icons','PassiveOnly') {
    if ((Get-Variable -Name $item).Value) { $opts += "--$item" }
}
foreach ($item in 'Wheelhouse','VideoWheelhouse','Foundry') {
    $value = (Get-Variable -Name $item).Value
    if ($value) { $opts += @("--$item",(Resolve-Path -LiteralPath $value).Path) }
}
& $python -I -B -X utf8 (Join-Path $PSScriptRoot 'deploy/setup.py') @opts
if ($LASTEXITCODE) { throw 'Deployment incomplete. Inspect the failed component before retrying.' }
