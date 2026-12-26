#Requires -Version 5.1
[CmdletBinding()]
param(
    [string]$PythonHome,
    [string]$Snapshot,
    [string]$Wheelhouse,
    [ValidateSet('poe','video','all')][string]$Environment = 'all',
    [switch]$Check,
    [switch]$Deep
)
$ErrorActionPreference = 'Stop'
$base = Join-Path $PSScriptRoot '../runtime/python'
if ($PythonHome) {
    if ($Check -or (Test-Path -LiteralPath $base)) { throw 'Use -PythonHome only to provision an absent runtime.' }
    $source = (Resolve-Path -LiteralPath $PythonHome).Path
    $exe = Join-Path $source 'python.exe'
    & $exe -I -B (Join-Path $PSScriptRoot 'runtime.py') provision
    if ($LASTEXITCODE) { throw 'Python provisioning failed.' }
}
$argsList = @('-I','-B',(Join-Path $PSScriptRoot 'runtime.py'),$(if ($Check) {'check'} else {'install'}),'--env',$Environment)
if ($Deep) { $argsList += '--deep' }
if ($Snapshot) { $argsList += @('--snapshot',(Resolve-Path -LiteralPath $Snapshot).Path) }
if ($Wheelhouse) { $argsList += @('--wheelhouse',(Resolve-Path -LiteralPath $Wheelhouse).Path) }
& (Join-Path $base 'python.exe') @argsList
if ($LASTEXITCODE) { throw 'Project Python validation or installation failed.' }
