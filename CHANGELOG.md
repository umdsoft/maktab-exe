# Changelog

Barcha sezilarli o'zgarishlar shu yerda yoziladi.

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)

## [2.0.0] — 2026-05-28

### 🚀 Performance (eng katta yutuq)

- **`asyncio.run()` per face olib tashlandi** — yagona persistent event loop bilan **290× tezroq**
- **FrameBus** (yangi) — kamera bir marta ochiladi, N viewer (oldin: N viewer = N RTSP session)
- YuNet auto-downscale (HD → 640px) — ONNX inference 2-4× tez
- OpenCV thread cheklash (`setNumThreads(1)`) — GIL contention pasaytirildi
- Quality filter Laplacian `CV_64F → CV_32F` (~10% tez)
- Cropper `INTER_LINEAR → INTER_AREA` (sifat + tezlik)
- httpx Connection pool limits (TCP handshake tejaladi)
- BLAKE2b frame hash (SHA256 o'rniga, kichik input)
- MOG2 motion history 500 → 200 (RAM ~15 MB)
- Camera `BUFFERSIZE 3 → 1` (stale frame yo'q)

### 💾 I/O

- SQLite cache 64MB → 16MB, mmap 256MB → 64MB, `wal_autocheckpoint` (kuchsiz HW uchun)
- LocalDatabase vector cache memory cap (50 MB)
- JPEG queue BLOB → disk Fernet shifrlangan fayllar (`data/queue_jpegs/YYYY-MM-DD/`)

### 🔐 Xavfsizlik (BREAKING — yangi default parol)

- **Web UI auth qo'shildi** (session login, default `admin123` — zudlik bilan o'zgartirish kerak!)
- CSRF token (X-CSRF-Token header, har state-changing endpoint)
- Rate limiter (login: 10/min, default: 60/min)
- HTTP security headers (nosniff, XFO=DENY, CSP, Referrer-Policy)
- PBKDF2 iteratsiya 100k → **600k** (NIST 2024)
- DPAPI explicit `CRYPTPROTECT_UI_FORBIDDEN` flag
- Path traversal validatsiya (`config_path`, photo upload)
- Symlink himoyasi (photo upload)
- Logger sensitive filter (JWT/Bearer/secret avtomatik yashirin)
- Update download — stream + on-the-fly SHA256 (yomon ZIP diskka tushmaydi)
- Photo storage transparent encryption (o'quvchi/o'qituvchi rasmlari)
- JPEG queue transparent encryption (Fernet, per-fayl)
- `subprocess.run(shell=True)` olib tashlandi (`sc.exe` full path)

### 🧵 Arxitektura

- Yagona persistent asyncio event loop alohida thread'da
- Backpressure semaphore (MAX_INFLIGHT_TASKS=50)
- `threading.Event` shutdown (bool race-condition'siz)
- Graceful resource cleanup (cv2, httpx, sqlite)
- Multi-camera fairness (short timeout, busy-wait yo'q)
- `net_monitor` shared event loop'da ishlaydi (alohida thread yo'q)
- `sync_manager` `asyncio.run()` try/except blokini xavfsiz wrapper bilan almashtirildi
- 3 darajali fallback: shared loop → running loop → asyncio.run()

### 📊 Observability (yangi)

- `core/metrics.py` — global MetricsRegistry singleton (thread-safe)
- `core/watchdog.py` — RAM/disk threshold monitoring + self-healing
  - RAM > 80% → backpressure kuchaytirish
  - Disk > 90% → queue cleanup
- `TaskSupervisor` — task crash → 3 restart/60s
- `GET /api/metrics` — JSON observability endpoint
- Dashboard real-time monitoring kartasi (har 5 sek)
- Davriy statistika log (har 30 sek detali)
- Frame bus subscriber sanog'i

### 🧹 Kod sifati

- `queue` → `face_queue` refs tozalandi (pyproject.toml, README)
- ConfigManager singleton: yangi path bilan qayta-init qabul qiladi
- Broad exception → aniq exceptionlar (qisman)
- 28 ta yangi unit/integration test qo'shildi

### 📦 Dependencies

- `psutil >= 5.9.0` qo'shildi (watchdog)
- Python 3.13 to'liq qo'llab-quvvatlash (eski strict pin'lar `>=` ga o'zgartirildi)

### 🧪 Test

- Eski: **241/241** unit test (oldindan)
- Yangi: **281/281** unit test + **12/12** smoke test
  - +10 ta frame_bus
  - +12 ta web security (auth, CSRF, rate limit, headers)
  - +8 ta queue encryption
  - +10 ta metrics/supervisor

### 📚 Hujjat

- `ARCHITECTURE.md` — yangi arxitektura diagrammasi + data flow
- `SECURITY.md` — threat model + crypto choices + v1→v2 zaifliklar
- `CHANGELOG.md` — bu fayl
- `REFACTOR_REPORT.md` + `REFACTOR_REPORT_V2.md` — to'liq before/after

### ⚠️ Breaking Changes

1. **Web UI auth talab qiladi** — birinchi marta `admin123` parol, zudlik bilan o'zgartirish kerak.
   Test rejimida `create_app(enable_security=False)` parametri bor.

2. **JPEG queue disk storage** — eski `jpeg_data` BLOB hali ham o'qiladi (backward compat),
   lekin yangi yozuvlar diskka boradi. Eski rekordlar shifrlanmaydi — migration kerak emas
   (cleanup retention bilan tabiiy o'tadi).

3. **Photo storage shifrlangan** — eski plaintext JPEG fayllar magic byte bo'yicha aniqlanib
   o'qiladi (backward compat). Yangi upload shifrlangan saqlanadi.

4. **Default parolni o'zgartiring!** Production'da `AGENT_ADMIN_PASSWORD` env yoki sozlamalar UI.

### 🛠️ Migration v1 → v2

```bash
# 1. Yangi dependencies
pip install -r requirements.txt

# 2. Default parol bilan login qiling
#    http://127.0.0.1:<port>/login
#    Parol: admin123

# 3. Sozlamalar UI orqali parolni o'zgartiring (kelajak versiya)
#    Yoki env: AGENT_ADMIN_PASSWORD=<yangi_parol>

# 4. Build (EXE)
pyinstaller agent.spec
```

## [1.0.0] — 2024-2026

Birinchi versiya.

- RTSP video monitoring
- YuNet face detection + SFace recognition
- Online/Offline rejim
- Lokal navbat (at-least-once)
- DPAPI shifrlash
- Flask + pywebview sozlamalar UI
- Windows Service
