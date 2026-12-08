@echo off
rem Copy FestibattleRE to a Linux host over SSH, into ~/festibattle.
rem
rem   deploy\seedbox\upload.bat user@host        everything: code, game data, saves, certificates
rem   deploy\seedbox\upload.bat user@host code   only the committed code (keeps the host's saves)
rem
rem SSH asks for the password once. Run it again after a failed upload:
rem files are overwritten, nothing on the host is deleted.
setlocal
cd /d "%~dp0..\.."
if "%~1"=="" (
  echo usage: deploy\seedbox\upload.bat user@host [code]
  exit /b 2
)
set "REMOTE=mkdir -p ~/festibattle && tar -xf - -C ~/festibattle"
if /i "%~2"=="code" (
  git archive --format=tar HEAD server lobby i18n deploy | ssh %1 "%REMOTE%"
) else (
  tar -cf - --exclude=__pycache__ --exclude=*.log --exclude=*.bak --exclude=nav_shot.png ^
    server lobby i18n deploy data/assets data/capture/raw data/capture/session1 data/chara_lib.json ^
    | ssh %1 "%REMOTE%"
)
if errorlevel 1 (
  echo [X] upload failed
  exit /b 1
)
echo [OK] uploaded to %1:~/festibattle
