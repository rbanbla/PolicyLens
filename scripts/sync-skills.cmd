@echo off
REM 공용 스킬 동기화 Windows wrapper.
REM scripts\sync-skills.ps1을 PowerShell로 실행합니다.

setlocal
set "SCRIPT_DIR=%~dp0"
set "POWERSHELL_EXE="

where pwsh >nul 2>nul
if not errorlevel 1 set "POWERSHELL_EXE=pwsh"

if "%POWERSHELL_EXE%"=="" (
  where powershell >nul 2>nul
  if not errorlevel 1 set "POWERSHELL_EXE=powershell"
)

if "%POWERSHELL_EXE%"=="" (
  echo 공용 스킬 동기화 실패: PowerShell이 필요합니다. 1>&2
  exit /b 1
)

"%POWERSHELL_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%sync-skills.ps1"
exit /b %ERRORLEVEL%
