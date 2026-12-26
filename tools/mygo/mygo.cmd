@echo off
setlocal
set "PATH=%~dp0..\..\.local\go\bin;%~dp0..\..\.local\go-path\bin;%PATH%"
mygo.exe %*
exit /b %errorlevel%
