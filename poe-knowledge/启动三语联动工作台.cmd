@echo off
chcp 65001 >nul
cd /d "%~dp0.."

:: 只复用本工作区且图鉴列表可用的服务，不终止占用端口的进程。
powershell -NoProfile -Command "$u='http://127.0.0.1:8765/api/'; try { $h=Invoke-RestMethod ($u+'health') -TimeoutSec 2; if ($h.service -eq 'poe-portal-server' -and $h.workspace -eq (Get-Location).Path) { $r=Invoke-RestMethod ($u+'kb/list?type=unique&limit=1') -TimeoutSec 3; if (($r.ok -and $null -ne $r.items) -or $r.status -eq 'NEEDS_SYNC') {exit 0} } } catch {}; if (8765 -in [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port) {exit 2}; exit 1"
if errorlevel 2 (
  echo 端口 8765 已被占用，或已有服务无法加载图鉴。请核对占用程序，关闭旧工作台后重试。
  pause
  exit /b 2
)
if not errorlevel 1 (
  start "" "http://127.0.0.1:8765/poe-knowledge/workbench.html"
  exit /b 0
)
".\tools\poe-kit\servers\Scripts\python.exe" -E -s -B -X utf8 "poe-knowledge\portal_server.py" --open --workbench
pause
