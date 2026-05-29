# ============================================================
# Maktab Agent — Build + Code Sign script (F.C33)
# ============================================================
# Foydalanish:
#   .\scripts\build_and_sign.ps1 -Channel stable -CertPassword $env:CERT_PASSWORD
#
# Talablar:
#   - PyInstaller o'rnatilgan (requirements.txt)
#   - signtool.exe (Windows SDK)
#   - Code signing certificate (.pfx fayl)
#   - Timestamp server URL (DigiCert: http://timestamp.digicert.com)
#
# Reproducible builds:
#   - Python versiyasi pin: 3.13.x
#   - Dependencies pin: requirements.txt
#   - PYTHONHASHSEED=0
# ============================================================

param(
    [string]$Channel = "stable",          # stable | beta | canary
    [string]$CertPath = ".\cert.pfx",     # PFX fayl yo'li (EV Code Sign)
    [string]$CertPassword = "",            # CI secret dan o'qing
    [string]$TimestampUrl = "http://timestamp.digicert.com",
    [string]$OutDir = ".\dist"
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

Write-Host "==> Maktab Agent build (channel: $Channel)" -ForegroundColor Cyan

# 1. Reproducible build env
$env:PYTHONHASHSEED = "0"
$env:SOURCE_DATE_EPOCH = (Get-Date -UFormat %s)

# 2. Versiya va channel'ni meta'ga yozish
$Version = (Get-Content "school_agent\__init__.py" | Select-String '__version__ = "(.+)"').Matches[0].Groups[1].Value
$BuildMeta = @{
    version = $Version
    channel = $Channel
    built_at = (Get-Date -Format "yyyy-MM-ddTHH:mm:ssZ")
    git_sha = (git rev-parse --short HEAD 2>$null)
}
$BuildMeta | ConvertTo-Json | Set-Content "school_agent\build_info.json" -Encoding utf8

Write-Host "Version: $Version, Channel: $Channel" -ForegroundColor Green

# 3. PyInstaller bilan EXE qurish
Write-Host "==> PyInstaller..." -ForegroundColor Cyan
Set-Location school_agent
& .\.venv\Scripts\pyinstaller.exe agent.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "PyInstaller fail" }
Set-Location ..

# 4. EXE yo'lini topish
$ExePath = ".\school_agent\dist\school_agent\SchoolAgent.exe"
if (-not (Test-Path $ExePath)) { throw "EXE topilmadi: $ExePath" }

Write-Host "EXE yaratildi: $ExePath" -ForegroundColor Green

# 5. Code signing (faqat cert mavjud bo'lsa)
if (Test-Path $CertPath) {
    Write-Host "==> Code signing..." -ForegroundColor Cyan
    $SignTool = "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.0.22621.0\x64\signtool.exe"
    if (-not (Test-Path $SignTool)) {
        $SignTool = "signtool.exe"  # PATH'da
    }
    & $SignTool sign `
        /f $CertPath `
        /p $CertPassword `
        /tr $TimestampUrl `
        /td sha256 `
        /fd sha256 `
        /d "Maktab Video Monitoring Agent" `
        /du "https://monitoring.xorazm.uz" `
        $ExePath
    if ($LASTEXITCODE -ne 0) { throw "signtool fail" }

    # Verify signature
    & $SignTool verify /pa /v $ExePath
    Write-Host "Code sign OK" -ForegroundColor Green
} else {
    Write-Warning "Cert topilmadi ($CertPath) — EXE imzosiz qurildi"
}

# 6. Channel-aware paketlash
$DistName = "SchoolAgent-$Version-$Channel"
$DistZip = Join-Path $OutDir "$DistName.zip"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
Compress-Archive -Path ".\school_agent\dist\school_agent\*" -DestinationPath $DistZip -Force

# 7. SHA-256 hash (server-side verify uchun)
$Hash = (Get-FileHash -Algorithm SHA256 $DistZip).Hash.ToLower()
"$Hash  $DistName.zip" | Set-Content "$DistZip.sha256"

Write-Host "==> Done!" -ForegroundColor Green
Write-Host "Output: $DistZip"
Write-Host "SHA256: $Hash"
