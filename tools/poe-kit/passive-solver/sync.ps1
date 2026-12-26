[CmdletBinding()]
param([switch]$Offline)
& (Join-Path $PSScriptRoot '../../../install.ps1') -PassiveOnly -Offline:$Offline
& (Join-Path $PSScriptRoot 'passive_solver.cmd') self-test --with-render
if ($LASTEXITCODE) { throw 'Solver or browser failed' }
