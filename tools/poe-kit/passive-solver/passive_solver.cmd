@echo off
setlocal EnableExtensions
set "SCRIPT_DIR=%~dp0"
set "POE2_PASSIVE_SOLVER_DIR=%SCRIPT_DIR%resources"
set "NODE_EXE=%SCRIPT_DIR%..\..\runtime\node\node.exe"
set "CLI_EXE=%SCRIPT_DIR%passive-solver-cli.exe"
set "RENDER_MJS=%SCRIPT_DIR%render_plan.mjs"
set "SYNC_PS1=%SCRIPT_DIR%sync.ps1"

if "%~1"=="" goto :usage

if /I "%~1"=="render" goto :do_render
if /I "%~1"=="sync" goto :do_sync
if /I "%~1"=="self-test" goto :do_selftest

if not exist "%CLI_EXE%" (
  echo {"ok":false,"error":"passive-solver-cli.exe missing; run tools/poe-kit/passive-solver/sync.ps1"}
  exit /b 1
)
"%CLI_EXE%" %*
exit /b %ERRORLEVEL%

:do_render
shift
set "ARGS="
:loop_render
if "%~1"=="" goto :run_render
set "ARGS=%ARGS% %1"
shift
goto :loop_render
:run_render
"%NODE_EXE%" "%RENDER_MJS%"%ARGS%
exit /b %ERRORLEVEL%

:do_sync
shift
set "ARGS="
:loop_sync
if "%~1"=="" goto :run_sync
set "ARGS=%ARGS% %1"
shift
goto :loop_sync
:run_sync
powershell -NoProfile -ExecutionPolicy Bypass -File "%SYNC_PS1%"%ARGS%
exit /b %ERRORLEVEL%

:do_selftest
if not exist "%CLI_EXE%" (
  echo {"ok":false,"error":"passive-solver-cli.exe missing; run tools/poe-kit/passive-solver/sync.ps1"}
  exit /b 1
)
if /I "%~2"=="--with-render" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$raw = & $env:CLI_EXE self-test; if ($LASTEXITCODE -ne 0) { Write-Output $raw; exit $LASTEXITCODE }; Write-Output $raw; $st = $raw | ConvertFrom-Json; if (-not $st.ok -or -not $st.sample_poe2j2) { exit 1 }; $tmp = Join-Path $env:TEMP ([guid]::NewGuid().ToString() + '.png'); & $env:NODE_EXE $env:RENDER_MJS --code $st.sample_poe2j2 --no-jewels --size 1920 --out $tmp; $ec = $LASTEXITCODE; if (Test-Path $tmp) { Remove-Item -Force $tmp }; exit $ec"
  exit /b %ERRORLEVEL%
)
"%CLI_EXE%" self-test
exit /b %ERRORLEVEL%

:usage
echo Usage: passive_solver.cmd ^<info^|sockets^|search^|solve^|path^|encode^|decode^|render^|self-test^|sync^> [args...]
exit /b 2
