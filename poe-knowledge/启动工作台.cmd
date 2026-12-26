@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo 正在启动 PoE 资料库工作台本地服务 (http://127.0.0.1:8765)...
".\tools\poe-kit\servers\Scripts\python.exe" -E -s -B -X utf8 "poe-knowledge\portal_server.py" --open
pause
