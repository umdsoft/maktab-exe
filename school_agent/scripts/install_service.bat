@echo off
REM ============================================================
REM Maktab Monitoring Agent — O'rnatish (Admin huquqi avtomatik)
REM ============================================================
REM Bu fayl PowerShell skriptini Administrator huquqi bilan
REM ishga tushiradi. Foydalanuvchi UAC dialog'da rozilik berishi shart.
REM
REM Ishga tushirish: Ushbu .bat fayl ustiga 2-marta bosing
REM (yoki Right-click -> Open).
REM ============================================================

setlocal

set "SCRIPT_DIR=%~dp0"
set "PS_SCRIPT=%SCRIPT_DIR%install_service.ps1"

if not exist "%PS_SCRIPT%" (
    echo XATO: install_service.ps1 topilmadi
    echo Yo'l: %PS_SCRIPT%
    pause
    exit /b 1
)

echo Administrator huquqlari so'ralmoqda...
echo (UAC dialog'da "Yes" tugmasini bosing)
echo.

REM PowerShell skriptni Admin sifatida ishga tushirish
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
    "Start-Process -FilePath 'powershell.exe' -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%PS_SCRIPT%' -Verb RunAs -Wait"

echo.
echo O'rnatish tugadi.
pause
endlocal
