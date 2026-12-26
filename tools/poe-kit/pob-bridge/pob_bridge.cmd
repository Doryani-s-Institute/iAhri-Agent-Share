@echo off
chcp 65001 >nul
"%~dp0..\servers\Scripts\python.exe" -E -s -B -X utf8 "%~dp0pob_bridge.py" %*
