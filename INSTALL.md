# 📦 O'RNATISH QO'LLANMASI — Maktab Monitoring Agent

**Versiya:** 2.3.0
**Platform:** Windows 10/11 (64-bit)
**Python:** 3.11+ (test qilingan: 3.13)

---

## 🚀 TEZKOR O'RNATISH (1 daqiqa)

### 1-qadam: Loyihani yuklab oling

```powershell
# Git bilan
git clone <repo-url> C:\SchoolAgent
cd C:\SchoolAgent

# Yoki ZIP'dan ajratib oling
```

### 2-qadam: Python muhitini tayyorlang

```powershell
cd school_agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3-qadam: ONNX modellarni yuklab oling

```powershell
# YuNet (yuz topish)
Invoke-WebRequest `
    -Uri "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx" `
    -OutFile "assets\models\face_detection_yunet_2023mar.onnx"

# SFace (yuz tanish)
Invoke-WebRequest `
    -Uri "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx" `
    -OutFile "assets\models\face_recognition_sface_2021dec.onnx"
```

### 4-qadam: Service o'rnatish (AVTORUN)

**Administrator sifatida:**

```powershell
# Variant A — .bat orqali (oddiy, UAC dialog bilan)
.\scripts\install_service.bat

# Variant B — PowerShell to'g'ridan
PowerShell -ExecutionPolicy Bypass -File .\scripts\install_service.ps1
```

Skript avtomatik:
- ✅ Service'ni ro'yxatga oladi
- ✅ **Boot'da avto-start** sozlaydi (kompyuter yonganda agent o'zi ishga tushadi)
- ✅ Recovery sozlaydi (xato bo'lsa avto-restart)
- ✅ Desktop'da "Maktab Sozlamalari" shortcut yaratadi
- ✅ Start Menu'ga qo'shadi
- ✅ Service'ni darhol ishga tushiradi

### 5-qadam: Sozlamalar UI ochish

Desktop'dagi **"Maktab Sozlamalari"** ikonkasiga ikki marta bosing.
- Default parol: `admin123`
- Birinchi loginda **avtomatik parol o'zgartirish sahifasi** ochiladi (zudlik bilan o'zgartiring!)

---

## 🏗️ ARXITEKTURA — Qanday ishlaydi?

```
┌──────────────────────────────────────────────────────┐
│ Windows boot                                          │
│   ↓                                                   │
│ SchoolMonitoringAgent service (auto-start)            │
│   ├── main.py SchoolAgent                            │
│   │     ├── Camera → Detect → Quality → Upload      │
│   │     ├── Watchdog (RAM/disk)                      │
│   │     ├── Backup scheduler (haftalik)              │
│   │     ├── Key rotation scheduler (yillik)          │
│   │     ├── Config file watcher (auto-reload)        │
│   │     ├── Auto-updater (har 6 soat)                │
│   │     └── Self-restart on update                   │
│   │                                                   │
│   └── Faqat SHU process kameralarni ochadi           │
│                                                       │
│ ─────────────────────────────────────────────         │
│                                                       │
│ User Desktop'dan UI ochadi (run_app.py)               │
│   ├── Flask web server (localhost:random port)       │
│   ├── pywebview native window                        │
│   └── Sozlamalar, dashboard, monitoring              │
│                                                       │
│   X bosilsa → faqat UI yopiladi, SERVICE DAVOM ETADI │
└──────────────────────────────────────────────────────┘
```

**Asosiy g'oya:**
- **Service** (background): doimo ishlaydi, kameralar, yuz topish, queue
- **UI** (foreground): operator kerak bo'lganda ochadi, X bosib yopadi

---

## 🌐 INTERNET YO'Q VAZIYAT

### Avtomatik OFFLINE rejim

1. **Internet OFFLINE** (`net_monitor` har 15 sek tekshiradi)
   - Yangi yuzlar → lokal SFace bilan tanish
   - Yuzlar **shifrlangan disk queue'ga** (`data/queue_jpegs/YYYY-MM-DD/`)
   - SQLite metadata + Fernet shifrlangan JPEG fayllar

2. **Internet QAYTDI** (avtomatik aniqlanadi)
   - `_sync_queue()` chaqiriladi
   - Pending yuzlar batch'lab markazga yuboriladi (25 ta'dan)
   - Server ACK → queue ack → fayl tozalanadi

3. **Boot ONLINE bilan pending bo'lsa** (BUG FIX W2)
   - Agent ishga tushishi bilan pending queue avtomatik yuboriladi
   - Oldin: faqat OFFLINE→ONLINE o'tganda — bo'lsa data yo'qolar edi

### Disk to'lib qolsa

- Watchdog disk > 90% bo'lsa, queue cleanup majburiy
- Eski ACK'lar darhol o'chiriladi
- Retention `config.json` da: `queue.retention_days` (default: 7)

---

## ⚙️ XIZMATNI BOSHQARISH

### Status tekshirish
```powershell
Get-Service SchoolMonitoringAgent
```

### Qayta ishga tushirish
```powershell
Restart-Service SchoolMonitoringAgent
```

### To'xtatish / Boshlash
```powershell
Stop-Service SchoolMonitoringAgent
Start-Service SchoolMonitoringAgent
```

### Loglarni ko'rish
```powershell
# Asosiy log (rotatsiyali, 10MB × 5)
Get-Content C:\SchoolAgent\school_agent\logs\agent.log -Tail 100 -Wait

# Audit log (90 kun saqlanadi)
Get-Content C:\SchoolAgent\school_agent\logs\audit.log -Tail 50
```

### Real-time diagnostika
Browser'da: `http://127.0.0.1:<port>/api/admin/diagnostics`
(port'ni `Get-Content logs\agent.log | Select-String "Flask"` bilan toping)

---

## 🔄 KOMPYUTER YOQILGANDA NIMA BO'LADI?

1. **Windows boot** → SCM SchoolMonitoringAgent service'ni ishga tushiradi
2. **Service `python service.py`** ishga tushadi
3. **`SchoolAgent.start()`** chaqiriladi:
   - Yagona asyncio event loop
   - Watchdog + supervisor + 3 ta scheduler
   - Barcha kameralar ulanadi (RTSP)
   - Net monitor boshlanadi
4. **Pending queue avtomatik** sync (W2 fix)
5. **Operator UI** ochishi shart EMAS — hammasi fonda ishlaydi

**Faqat sozlash yoki monitoring kerak bo'lganda Desktop'dagi shortcut'ni bosing.**

---

## 🛑 O'CHIRISH

```powershell
# Administrator sifatida
.\scripts\uninstall_service.bat
```

Skript:
- ✅ Service'ni to'xtatadi
- ✅ Ro'yxatdan o'chiradi
- ✅ Shortcut'larni o'chiradi
- ⚠️ **Ma'lumotlar SAQLANADI** (`data/` katalog) — kerak bo'lsa qo'lda o'chiring

---

## 🔧 KONFIGURATSIYA

### config.json (asosiy sozlamalar)
```json
{
  "school_code": "XOR-042",
  "school_name": "42-umumiy o'rta ta'lim maktabi",
  "server_url": "https://monitoring.xorazm.uz",
  "auth": {
    "client_id": "...",
    "client_secret": "..."
  },
  "cameras": [
    {"id": "cam-1", "name": "Asosiy kirish", "rtsp": "rtsp://..."}
  ],
  "runtime": {
    "max_inflight_tasks": 50,
    "watchdog_ram_threshold": 80
  }
}
```

### Environment variables

| Variable | Default | Maqsad |
|---|---|---|
| `AGENT_LOG_JSON` | `0` | `1` — JSON structured log (Loki/ELK uchun) |
| `AGENT_ADMIN_PASSWORD` | (yo'q) | Birinchi run'da default parol o'rniga |
| `AGENT_PII_FIELDS` | `phone,birth_date` | Shifrlanadigan PII maydonlar |

### Per-school overrides
`data/school_overrides.json` qo'shing:
```json
{
  "school_code": "XOR-042",
  "approved_by": "director@school",
  "approved_at": "2026-05-28",
  "overrides": {
    "quality": {"min_face_px": 100}
  }
}
```

### Hot-reload (restart kerak emas)
```powershell
# HTTP orqali (login + CSRF token bilan)
curl -X POST http://127.0.0.1:<port>/api/admin/reload-config

# Yoki signal (Service'da yo'q, faqat script rejim)
# kill -HUP <pid>
```

Yoki `config.json`'ni o'zgartiring — **file watcher 10 sek'da avtomatik reload qiladi**.

---

## 🆘 MUAMMOLARNI HAL QILISH

### Service ishga tushmayapti

```powershell
# Holatni tekshirish
Get-Service SchoolMonitoringAgent | Format-List
sc.exe query SchoolMonitoringAgent

# Logni o'qish
Get-Content school_agent\logs\agent.log -Tail 200

# Windows Event Viewer
eventvwr.msc → Windows Logs → Application
```

### Kamera ulanmayapti
- `config.json` da RTSP URL to'g'rimi tekshiring
- `ping <camera_ip>` ishlayaptimi?
- Kamera firewall'da ruxsat bormi?
- Diagnostics endpoint: `GET /api/admin/diagnostics` → `cameras` bo'limini ko'ring

### Disk to'lib qoldi
```powershell
# Queue tozalash
Get-ChildItem school_agent\data\queue_jpegs -Recurse | Measure-Object -Property Length -Sum

# Manual cleanup (xavfli — backup oling)
# Yoki: config.json'da `queue.retention_days` ni pasaytiring
```

### Default parol bilan kirilmayapti
```powershell
# Resetting auth.dat ni o'chirish (yangi default admin123 yaratiladi)
Remove-Item school_agent\data\auth.dat
Restart-Service SchoolMonitoringAgent
```

---

## 📋 NIMA AVTOMATIK QILINADI?

| Vazifa | Frequency | Joy |
|---|---|---|
| Boot'da avto-start | OS boot | Windows Service |
| RAM/disk monitoring | Har 10 sek | Watchdog |
| Network status check | Har 15 sek | NetMonitor |
| Statistika log | Har 30 sek | Stats logger |
| WAL checkpoint | 250 sahifa | SQLite |
| Yangilanish tekshirish | Har 6 soat | Updater scheduler |
| Vacuum (DB cleanup) | Tunda 00:00 | Vacuum scheduler |
| **Haftalik backup** | Yakshanba 02:00 | Backup scheduler |
| **Yillik key rotation** | 1-yanvar 03:00 | Key scheduler |
| Config file watch | Har 10 sek | Config watcher |
| Rate limit cleanup | Har 1 soat | Rate limiter |
| Pending queue sync | Boot'da + net change | Sync manager |
| Crash detect → restart | TaskSupervisor | 3 marta 60s ichida |

---

## 📞 YORDAM

Loglar: `school_agent/logs/agent.log` + `audit.log`
Issue: Loyiha GitHub issue'lariga yozing
Email: raqamlashtirish@xorazm.uz
