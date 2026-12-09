@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

set "PY_ARGS="
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" (
  set "PY="
  for /f "delims=" %%P in ('where python.exe 2^>nul') do if not defined PY set "PY=%%P"
)
if not defined PY (
  for /f "delims=" %%P in ('where py.exe 2^>nul') do if not defined PY set "PY=%%P"
  set "PY_ARGS=-3"
)
if not defined PY (
  echo [X] 找不到 Python 3。
  goto failed
)
"%PY%" %PY_ARGS% -c "import msgpack" >nul 2>nul
if errorlevel 1 (
  echo [X] Python 無法載入 msgpack。請使用已安裝 msgpack 的 Python 3。
  goto failed
)

rem Device and LAN settings: environment, then server\settings.local.json.
set "CFG_OK="
for /f "usebackq tokens=1,* delims==" %%A in (`"%PY%" %PY_ARGS% server\local_settings.py --batch`) do (
  set "CFG_%%A=%%B"
  set "CFG_OK=1"
)
if not defined CFG_OK (
  echo [X] 無法讀取本機設定。請執行 python server\local_settings.py 查看錯誤。
  goto failed
)
if not defined CFG_GUEST_HOST (
  echo [X] 尚未設定這台電腦的區網位址。請在 server\settings.local.json 設定 "guest_host"，或設定環境變數 DGS_GUEST_HOST。
  goto failed
)

if /i "%~1"=="_server" goto server

"%PY%" %PY_ARGS% lobby\lan_room_server.py --check-running
if not errorlevel 1 goto ready
start "FestibattleRE LAN Rooms" "%ComSpec%" /d /c call "%~f0" _server
for /l %%N in (1,1,8) do (
  "%PY%" %PY_ARGS% lobby\lan_room_server.py --check-running
  if not errorlevel 1 goto ready
  ping -n 2 127.0.0.1 >nul
)
echo [X] 共用本機伺服器未就緒。請查看 FestibattleRE LAN Rooms 視窗。
goto failed

:ready
echo [OK] Main 與 Guest 共用房間服務已就緒。
"%PY%" %PY_ARGS% -c "import socket; socket.create_connection(('127.0.0.1', 8090), timeout=1).close()" >nul 2>nul
if errorlevel 1 (
  start "FestibattleRE Dashboard" "%PY%" %PY_ARGS% -u server\savedata_server.py
)
start "" "http://127.0.0.1:8090/"
if /i "%~1"=="game" (
  "%CFG_ADB%" -s "%CFG_MAIN_SERIAL%" shell am force-stop %CFG_GAME_PACKAGE%
  "%CFG_ADB%" -s "%CFG_MAIN_SERIAL%" shell am start -n %CFG_GAME_ACTIVITY%
)
exit /b 0

:server
rem Guest RE pins the room service certificate it was built with: prizm_guest.crt
rem (server\make_prizm_cert.py) for current builds, prizm_lan.crt for older ones.
set "PRIZM_CERT=server\certs\prizm_lan.crt"
if exist "server\certs\prizm_guest.crt" set "PRIZM_CERT=server\certs\prizm_guest.crt"
"%PY%" %PY_ARGS% -u lobby\lan_room_server.py --guest-host "%CFG_GUEST_HOST%" --guest-prizm-cert "%PRIZM_CERT%" --guest-artwork-port 4480
if not errorlevel 1 exit /b 0

:failed
pause
exit /b 1
