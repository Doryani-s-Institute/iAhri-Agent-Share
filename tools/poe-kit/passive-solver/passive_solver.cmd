@echo off
setlocal EnableExtensions DisableDelayedExpansion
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

if not exist "%CLI_EXE%" goto :missing_cli
if exist "%CLI_EXE%\" goto :missing_cli
"%CLI_EXE%" %*
exit /b %ERRORLEVEL%

:do_render
if not exist "%NODE_EXE%" goto :missing_node
if exist "%NODE_EXE%\" goto :missing_node
if not exist "%RENDER_MJS%" goto :missing_render
if exist "%RENDER_MJS%\" goto :missing_render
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
if not exist "%CLI_EXE%" goto :missing_cli
if exist "%CLI_EXE%\" goto :missing_cli
if /I "%~2"=="--with-render" goto :do_selftest_render
"%CLI_EXE%" self-test
exit /b %ERRORLEVEL%

:do_selftest_render
if not exist "%NODE_EXE%" goto :missing_node
if exist "%NODE_EXE%\" goto :missing_node
if not exist "%RENDER_MJS%" goto :missing_render
if exist "%RENDER_MJS%\" goto :missing_render
powershell -NoProfile -NonInteractive -File "%SCRIPT_DIR%verify_render.ps1"
exit /b %ERRORLEVEL%

:missing_cli
echo {"ok":false,"error":"passive-solver-cli.exe missing; run tools/poe-kit/passive-solver/sync.ps1"}
exit /b 1

:missing_node
echo {"ok":false,"error":"node.exe missing; expected tools/runtime/node/node.exe"}
exit /b 1

:missing_render
echo {"ok":false,"error":"render_plan.mjs missing"}
exit /b 1

:usage
echo Usage: passive_solver.cmd ^<info^|sockets^|search^|solve^|path^|encode^|decode^|render^|self-test^|sync^> [args...]
exit /b 2
