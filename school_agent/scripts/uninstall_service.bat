@echo off
REM Maktab Monitoring Agent — O'chirish (Admin avtomatik)

setlocal
set "SCRIPT_DIR=%~dp0"
set "PS_SCRIPT=%SCRIPT_DIR%uninstall_service.ps1"

if not exist "%PS_SCRIPT%" (
    echo XATO: uninstall_service.ps1 topilmadi
    pause
    exit /b 1
)

echo Administrator huquqlari so'ralmoqda...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
    "Start-Process -FilePath 'powershell.exe' -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%PS_SCRIPT%' -Verb RunAs -Wait"

pause
endlocal
