# ============================================================
# Maktab Monitoring Agent — O'CHIRISH skripti
# ============================================================
# Foydalanish (Administrator):
#   PowerShell -ExecutionPolicy Bypass -File uninstall_service.ps1
#
# Vazifalari:
#   1. Service'ni to'xtatish
#   2. Service'ni ro'yxatdan o'chirish
#   3. Start Menu va Desktop shortcut'larni o'chirish
#   4. (Ixtiyoriy) Ma'lumotlarni saqlab qoldirish
#
# DIQQAT: Bu skript /data/ kataloglarini O'CHIRMAYDI
# (queue, photos, vectors, audit log saqlanadi).
# To'liq o'chirish uchun keyin /data/ ni qo'lda o'chiring.
# ============================================================

#Requires -RunAsAdministrator

$ServiceName = "SchoolMonitoringAgent"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$ServicePy = Join-Path $ProjectDir "service.py"

Write-Host "==========================================" -ForegroundColor Yellow
Write-Host "Maktab Monitoring Agent - O'chirish" -ForegroundColor Yellow
Write-Host "==========================================" -ForegroundColor Yellow

# 1. Service to'xtatish
$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($svc) {
    Write-Host "[1/3] Service to'xtatilmoqda..." -ForegroundColor Yellow
    if ($svc.Status -ne 'Stopped') {
        Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 3
    }
    Write-Host "  OK" -ForegroundColor Green

    # 2. Service o'chirish
    Write-Host "[2/3] Service ro'yxatdan o'chirilmoqda..." -ForegroundColor Yellow
    if (Test-Path $VenvPython) {
        & $VenvPython $ServicePy remove 2>&1 | Out-Null
    } else {
        $sc = Join-Path $env:SystemRoot "System32\sc.exe"
        & $sc delete $ServiceName | Out-Null
    }
    Write-Host "  OK" -ForegroundColor Green
} else {
    Write-Host "Service topilmadi (oldindan o'chirilgan?)" -ForegroundColor Yellow
}

# 3. Shortcuts o'chirish
Write-Host "[3/3] Shortcut'lar tozalanmoqda..." -ForegroundColor Yellow
$startMenu = Join-Path ([Environment]::GetFolderPath('CommonStartMenu')) "Programs\Maktab Monitoring Agent.lnk"
$desktop = Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) "Maktab Sozlamalari.lnk"
foreach ($s in @($startMenu, $desktop)) {
    if (Test-Path $s) {
        Remove-Item -Path $s -Force -ErrorAction SilentlyContinue
        Write-Host "  O'chirildi: $s" -ForegroundColor Green
    }
}

Write-Host ""
Write-Host "==========================================" -ForegroundColor Green
Write-Host "O'CHIRISH TUGADI" -ForegroundColor Green
Write-Host "==========================================" -ForegroundColor Green
Write-Host ""
Write-Host "Ma'lumotlar saqlangan joy:" -ForegroundColor Cyan
Write-Host "  $ProjectDir\data\  (queue, photos, vectors)" -ForegroundColor White
Write-Host "  $ProjectDir\logs\  (agent.log, audit.log)" -ForegroundColor White
Write-Host ""
Write-Host "To'liq o'chirish uchun yuqoridagi kataloglarni qo'lda o'chiring." -ForegroundColor Yellow
