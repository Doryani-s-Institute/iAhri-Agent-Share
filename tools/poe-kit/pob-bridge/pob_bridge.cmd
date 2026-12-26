@echo off
chcp 65001 >nul
"%~dp0..\servers\Scripts\python.exe" "%~dp0pob_bridge.py" %*
