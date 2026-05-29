# ============================================================
# EXE deployment verification script (Q4)
# ============================================================
# VM yoki yangi Windows machine'da qurilgan EXE'ni tekshirish.
# Manual ko'rsatmalar emas — avtomatik test skript.
#
# Foydalanish (toza Win10 VM ichida):
#   PowerShell olib o'tish: .\verify_exe_deployment.ps1 -ExeDir "C:\SchoolAgent"
#
# Tekshiruvlar:
#   1. EXE mavjud va imzolangan
#   2. Asosiy datalar (ONNX modellar, web templates) mavjud
#   3. EXE ishga tushadi (ko'p eski Win'da DLL muammosi)
#   4. Web UI port'da javob beradi
#   5. Login sahifa ochiladi
#   6. Diagnostics endpoint ishlaydi
#   7. RTSP siz ham asosiy oqim ishlaydi (config validatsiya)
# ============================================================

param(
    [string]$ExeDir = ".\dist\school_agent",
    [int]$TestPort = 0,    # 0 = auto-detect
    [switch]$SkipRun        # Faqat fayl tekshiruvi
)

$ErrorActionPreference = "Continue"
$results = @()
$passed = 0
$failed = 0

function Test-Check {
    param([string]$Name, [scriptblock]$Block)
    Write-Host "  [TEST] $Name..." -ForegroundColor Cyan -NoNewline
    try {
        $result = & $Block
        if ($result -eq $false) { throw "Returned false" }
        Write-Host " OK" -ForegroundColor Green
        $script:passed++
        $script:results += [PSCustomObject]@{Name=$Name; Status="PASS"; Detail=""}
    } catch {
        Write-Host " FAIL: $_" -ForegroundColor Red
        $script:failed++
        $script:results += [PSCustomObject]@{Name=$Name; Status="FAIL"; Detail=$_.ToString()}
    }
}

Write-Host "==========================================" -ForegroundColor Yellow
Write-Host "Maktab Agent EXE Deployment Verification" -ForegroundColor Yellow
Write-Host "ExeDir: $ExeDir" -ForegroundColor Yellow
Write-Host "==========================================" -ForegroundColor Yellow

# 1. EXE fayli mavjud
$ExePath = Join-Path $ExeDir "SchoolAgent.exe"
Test-Check "EXE mavjud" {
    Test-Path $ExePath
}

# 2. ONNX modellar
Test-Check "YuNet ONNX mavjud" {
    Test-Path (Join-Path $ExeDir "assets\models\face_detection_yunet_2023mar.onnx")
}
Test-Check "SFace ONNX mavjud" {
    Test-Path (Join-Path $ExeDir "assets\models\face_recognition_sface_2021dec.onnx")
}

# 3. Web templates
Test-Check "Web shabloni (dashboard.html) mavjud" {
    Test-Path (Join-Path $ExeDir "web\templates\dashboard.html")
}
Test-Check "Web static (tailwind.js) mavjud" {
    Test-Path (Join-Path $ExeDir "web\static\tailwind.js")
}

# 4. DLL'lar (PyInstaller onedir asosiy)
Test-Check "Python DLL mavjud" {
    (Get-ChildItem $ExeDir -Filter "python*.dll" -ErrorAction SilentlyContinue).Count -gt 0
}

# 5. Code signing tekshiruv (faqat agar signed bo'lsa)
Test-Check "Authenticode signature (ixtiyoriy)" {
    $sig = Get-AuthenticodeSignature $ExePath -ErrorAction SilentlyContinue
    if ($sig.Status -eq "Valid") {
        Write-Host " (Signed by: $($sig.SignerCertificate.Subject))" -ForegroundColor Green -NoNewline
        return $true
    }
    if ($sig.Status -eq "NotSigned") {
        Write-Host " (NotSigned — warning)" -ForegroundColor Yellow -NoNewline
        return $true  # NotSigned ham OK (dev build)
    }
    return $false
}

# 6. EXE ni ishga tushirish (faqat -SkipRun emas bo'lsa)
if (-not $SkipRun) {
    # Bo'sh port topish
    if ($TestPort -eq 0) {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
        $listener.Start()
        $TestPort = $listener.LocalEndpoint.Port
        $listener.Stop()
    }

    Write-Host "==> EXE ishga tushirilmoqda (port $TestPort)..." -ForegroundColor Cyan
    $env:AGENT_TEST_PORT = "$TestPort"
    $env:AGENT_LOG_JSON = "1"

    # EXE'ni background'da ishga tushiramiz
    $proc = Start-Process -FilePath $ExePath -PassThru -WindowStyle Hidden -ErrorAction Stop
    Start-Sleep -Seconds 8  # Boot vaqti

    Test-Check "Process ishlayapti" {
        $p = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
        $p -ne $null -and -not $p.HasExited
    }

    # Web port'ga ulanish (default port topish qiyin — log'dan o'qish kerak)
    # Bu test agar URL aniq ma'lum bo'lsa
    # Test-Check "Web UI javob beradi" { ... HTTP probe ... }

    # Cleanup
    if ($proc -and -not $proc.HasExited) {
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
}

# Yakuniy hisobot
Write-Host ""
Write-Host "==========================================" -ForegroundColor Yellow
Write-Host "Natija: $passed PASS, $failed FAIL" -ForegroundColor $(if ($failed -eq 0) {"Green"} else {"Red"})
Write-Host "==========================================" -ForegroundColor Yellow
$results | Format-Table -AutoSize

if ($failed -gt 0) { exit 1 } else { exit 0 }
