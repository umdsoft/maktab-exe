# ============================================================
# Maktab Monitoring Agent — Windows Service O'RNATISH skripti
# ============================================================
# Foydalanish (Administrator sifatida):
#   PowerShell -ExecutionPolicy Bypass -File install_service.ps1
#
# Yoki .bat fayl orqali:
#   Right-click install_service.bat -> Run as administrator
#
# Vazifalari:
#   1. Mavjud service'ni to'xtatish (agar bor)
#   2. Service'ni ro'yxatga olish (`python service.py install`)
#   3. Auto-start sozlash (kompyuter yonganda avto ishga tushadi)
#   4. Recovery sozlash (xato bo'lsa avto restart)
#   5. Settings UI uchun Start Menu shortcut
#   6. Service'ni darhol ishga tushirish
#
# Talab:
#   - Administrator huquqi
#   - Python 3.11+ o'rnatilgan
#   - Project root'da `.venv` muhit
# ============================================================

#Requires -RunAsAdministrator

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# Paths (script joyiga nisbatan)
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$ServicePy = Join-Path $ProjectDir "service.py"
$RunAppPy = Join-Path $ProjectDir "run_app.py"
$ServiceName = "SchoolMonitoringAgent"

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "Maktab Monitoring Agent - O'rnatish" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host ""

# 1. Talablarni tekshirish
Write-Host "[1/6] Talablarni tekshirish..." -ForegroundColor Yellow

if (-not (Test-Path $VenvPython)) {
    Write-Host "  XATO: Python venv topilmadi: $VenvPython" -ForegroundColor Red
    Write-Host "  Avval venv yarating: python -m venv .venv" -ForegroundColor Yellow
    Write-Host "  va dependencies o'rnating: pip install -r requirements.txt" -ForegroundColor Yellow
    exit 1
}

if (-not (Test-Path $ServicePy)) {
    Write-Host "  XATO: service.py topilmadi: $ServicePy" -ForegroundColor Red
    exit 1
}

# pywin32 borligini tekshirish
$pywin32Check = & $VenvPython -c "import win32serviceutil; print('OK')" 2>&1
if ($pywin32Check -ne "OK") {
    Write-Host "  XATO: pywin32 o'rnatilmagan. pip install pywin32 ishlatib o'rnating." -ForegroundColor Red
    exit 1
}

Write-Host "  OK" -ForegroundColor Green

# 2. Eski service'ni to'xtatish va o'chirish (agar mavjud bo'lsa)
Write-Host "[2/6] Mavjud service'ni tekshirish..." -ForegroundColor Yellow
$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "  Mavjud service topildi, to'xtatilmoqda..." -ForegroundColor Yellow
    Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    # Remove
    & $VenvPython $ServicePy remove 2>&1 | Out-Null
    Start-Sleep -Seconds 2
    Write-Host "  Eski service o'chirildi" -ForegroundColor Green
} else {
    Write-Host "  Mavjud service yo'q (toza o'rnatish)" -ForegroundColor Green
}

# 3. Service ro'yxatga olish
Write-Host "[3/6] Service ro'yxatga olinmoqda..." -ForegroundColor Yellow
& $VenvPython $ServicePy install 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "  XATO: Service install fail (exit code: $LASTEXITCODE)" -ForegroundColor Red
    exit 1
}
Write-Host "  OK" -ForegroundColor Green

# 4. Auto-start sozlash (Windows boot da)
Write-Host "[4/6] Avto-start sozlash (boot'da avto ishga tushadi)..." -ForegroundColor Yellow
$sc = Join-Path $env:SystemRoot "System32\sc.exe"
& $sc config $ServiceName start= auto | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-Host "  OK - avto-start yoqildi" -ForegroundColor Green
} else {
    Write-Host "  OGOHLANTIRISH: avto-start sozlanmadi (exit: $LASTEXITCODE)" -ForegroundColor Yellow
}

# Recovery sozlash (xato bo'lsa avto restart)
& $sc failure $ServiceName reset= 86400 actions= restart/60000/restart/60000/restart/60000 | Out-Null
Write-Host "  Recovery: 60s da auto-restart (3 marta urinish)" -ForegroundColor Green

# 5. Settings UI uchun Start Menu shortcut
Write-Host "[5/6] Settings UI shortcut..." -ForegroundColor Yellow
$startMenuPath = [Environment]::GetFolderPath('CommonStartMenu')
$shortcutPath = Join-Path $startMenuPath "Programs\Maktab Monitoring Agent.lnk"
try {
    $WshShell = New-Object -ComObject WScript.Shell
    $Shortcut = $WshShell.CreateShortcut($shortcutPath)
    $Shortcut.TargetPath = $VenvPython
    $Shortcut.Arguments = "`"$RunAppPy`""
    $Shortcut.WorkingDirectory = $ProjectDir
    $Shortcut.Description = "Maktab Agenti — Sozlamalar"
    $iconPath = Join-Path $ProjectDir "assets\icons\app_icon.ico"
    if (Test-Path $iconPath) {
        $Shortcut.IconLocation = $iconPath
    }
    $Shortcut.Save()
    Write-Host "  OK - Start Menu'da yaratildi" -ForegroundColor Green
} catch {
    Write-Host "  OGOHLANTIRISH: shortcut yaratilmadi: $_" -ForegroundColor Yellow
}

# Desktop shortcut ham
$desktopPath = [Environment]::GetFolderPath('CommonDesktopDirectory')
$desktopShortcut = Join-Path $desktopPath "Maktab Sozlamalari.lnk"
try {
    $Shortcut = $WshShell.CreateShortcut($desktopShortcut)
    $Shortcut.TargetPath = $VenvPython
    $Shortcut.Arguments = "`"$RunAppPy`""
    $Shortcut.WorkingDirectory = $ProjectDir
    $Shortcut.Description = "Maktab Agenti — Sozlamalar oynasi"
    if (Test-Path $iconPath) {
        $Shortcut.IconLocation = $iconPath
    }
    $Shortcut.Save()
    Write-Host "  OK - Desktop'da yaratildi" -ForegroundColor Green
} catch {
    Write-Host "  OGOHLANTIRISH: desktop shortcut: $_" -ForegroundColor Yellow
}

# 6. Service'ni ishga tushirish
Write-Host "[6/6] Service ishga tushirilmoqda..." -ForegroundColor Yellow
Start-Service -Name $ServiceName -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3

$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($svc -and $svc.Status -eq 'Running') {
    Write-Host "  OK - Service ishlayapti" -ForegroundColor Green
} else {
    Write-Host "  OGOHLANTIRISH: Service hali ishga tushmadi. Status: $($svc.Status)" -ForegroundColor Yellow
    Write-Host "  Logs: $ProjectDir\logs\agent.log" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "==========================================" -ForegroundColor Green
Write-Host "O'RNATISH MUVAFFAQIYATLI YAKUNLANDI" -ForegroundColor Green
Write-Host "==========================================" -ForegroundColor Green
Write-Host ""
Write-Host "Foydalanish:" -ForegroundColor Cyan
Write-Host "  - Sozlamalar UI: Desktop yoki Start Menu'dan 'Maktab Sozlamalari'" -ForegroundColor White
Write-Host "  - Default parol: admin123 (zudlik bilan o'zgartiring)" -ForegroundColor Yellow
Write-Host ""
Write-Host "Boshqarish:" -ForegroundColor Cyan
Write-Host "  Status:  Get-Service $ServiceName" -ForegroundColor Gray
Write-Host "  Start:   Start-Service $ServiceName" -ForegroundColor Gray
Write-Host "  Stop:    Stop-Service $ServiceName" -ForegroundColor Gray
Write-Host "  Restart: Restart-Service $ServiceName" -ForegroundColor Gray
Write-Host ""
Write-Host "Boot'da avto ishga tushadi. UI X bosilsa, agent ishlashda davom etadi." -ForegroundColor Green
Write-Host ""
