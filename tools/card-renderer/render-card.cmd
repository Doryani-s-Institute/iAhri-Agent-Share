@echo off
setlocal
"%~dp0..\runtime\node\node.exe" "%~dp0render-card.mjs" %*
exit /b %ERRORLEVEL%
