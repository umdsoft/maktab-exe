# 🎓 MAKTAB AGENTI — AI Video Monitoring (Xorazm)

**Versiya:** 2.3.0 | **Status:** Production-ready

Maktablar uchun AI video monitoring tizimi. RTSP kameralardan yuzlarni
aniqlaydi, onlayn bo'lsa markazga yuboradi, oflayn bo'lsa lokal SFace bilan
tanib navbatga saqlaydi. Davomat **kameralar orqali avtomatik** belgilanadi.

---

## ⚡ Tezkor boshlash

```powershell
# 1. Loyihani klonlash
git clone <repo-url> C:\SchoolAgent

# 2. Python muhit + dependencies
cd C:\SchoolAgent\school_agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. AVTORUN o'rnatish (Administrator):
.\scripts\install_service.bat

# 4. Desktop'dagi "Maktab Sozlamalari" shortcut'idan UI ochish
# Default parol: admin123 (avtomatik o'zgartirish sahifasi ochiladi)
```

**Batafsil:** [INSTALL.md](INSTALL.md) — to'liq o'rnatish qo'llanmasi

---

## 🏗️ Arxitektura (qisqacha)

```
[Windows Boot]
    ↓
[SchoolMonitoringAgent Service (avto-start)]
    ↓
[main.py SchoolAgent]
    ├─ Cameras (RTSP) ─→ FrameBus ─→ Detect (YuNet) ─→ Quality ─→ Crop
    │                                                                ↓
    ├─ Shared event loop ────────────→ sync_manager.process_face
    │                                       ├─ ONLINE: api.upload
    │                                       └─ OFFLINE: queue.push (encrypted disk)
    │
    ├─ Watchdog (RAM/disk/CPU) ─→ Backpressure adapt
    ├─ TaskSupervisor ─→ Auto-restart on crash
    ├─ Schedulers: backup, key rotation, vacuum, updater, config watcher
    └─ Audit log (90 kun retention)

[User Desktop ↓]
[Settings UI (run_app.py)] ← ALOHIDA process
    └─ X bosilsa: faqat UI yopiladi, SERVICE DAVOM ETADI
```

---

## 🔑 Asosiy xususiyatlar

| Kategoriya | Xususiyat |
|---|---|
| **Avtomatik** | Boot'da avto-start (Windows Service), TaskSupervisor, schedulers |
| **Performance** | 395× async, Frame hash skip, JPEG cache, adaptive quality, ONNX executor |
| **Offline** | Disk shifrlangan queue, SFace lokal tanish, internet qaytishi bilan avto-sync |
| **Xavfsizlik** | TLS pinning, audit log, PII encrypt (Fernet+DPAPI), PBKDF2 600k, CSRF, rate limit, account lockout |
| **Compliance** | GDPR-like right-to-erasure, consent management, audit trail |
| **Operations** | Backup/restore UI, key rotation, hot-reload, diagnostics endpoint, auto-update + service restart |
| **Observability** | `/api/metrics`, `/api/admin/diagnostics`, structured JSON logging, dashboard charts |

---

## 📚 Hujjatlar

| Fayl | Maqsad |
|---|---|
| [INSTALL.md](INSTALL.md) | O'rnatish qo'llanmasi (Windows Service + autorun) |
| [API.md](API.md) | REST API hujjati (38+ endpoint) |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Arxitektura, data flow, concurrency model |
| [SECURITY.md](SECURITY.md) | Threat model, crypto, vulnerability fixes |
| [CHANGELOG.md](CHANGELOG.md) | Versiya tarixi |
| [`school_agent/`](school_agent/) | Asosiy kod |

---

## 🛠️ Texnologiyalar

- **AI:** YuNet (yuz topish) + SFace (128-d embedding) — OpenCV ONNX
- **Backend:** Python 3.11-3.13, asyncio (yagona event loop), threading
- **Storage:** SQLite (WAL), Fernet AES-256, Windows DPAPI (CurrentUser)
- **Web:** Flask + Tailwind + pywebview (native window, brauzer kerak emas)
- **Service:** pywin32 (Windows Service + autorun + recovery)
- **Network:** httpx (HTTP/2, TLS pinning option), JSON API
- **Test:** pytest (333+ test), benchmark, smoke, integration

---

## 🧪 Test

```powershell
cd school_agent
.\.venv\Scripts\python.exe -m pytest tests/ -v   # 333+ test
.\.venv\Scripts\python.exe -m tests.smoke_test    # 20 ta
.\.venv\Scripts\python.exe -m tests.benchmark_perf
```

---

## 📋 Boshqarish

```powershell
Get-Service SchoolMonitoringAgent    # Status
Restart-Service SchoolMonitoringAgent # Restart
Stop-Service SchoolMonitoringAgent   # To'xtatish
```

UI orqali: Desktop'dagi "Maktab Sozlamalari" shortcut

---

## 🔒 Xavfsizlik (eslatma)

- `data/agent.key`, `*.db`, `data/photos/`, loglar **commit qilinmaydi** (`.gitignore`)
- Vektorlar Fernet (AES-128-CBC + HMAC-SHA256) shifrlangan
- DPAPI bilan kalit machine-bound
- Default parol `admin123` — **birinchi loginda zudlik bilan o'zgartiring!**
- Photos shifrlangan (transparent encrypt/decrypt)
- JPEG queue shifrlangan disk fayllar

---

## 📞 Yordam

- Loglar: `school_agent/logs/agent.log`, `audit.log`
- Diagnostika: `GET /api/admin/diagnostics`
- Issue tracker: GitHub
- Email: raqamlashtirish@xorazm.uz

---

**Xorazm viloyati Hokimligi — Raqamlashtirish va sun'iy intellektni rivojlantirish bo'limi**
