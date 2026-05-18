# Maktab Video Monitoring Agent

**Xorazm viloyati Hokimligi - Raqamlashtirish va sun'iy intellektni rivojlantirish bo'limi**

Sun'iy intellekt asosidagi video monitoring tizimining maktab tomonidagi dasturiy ta'minoti (Windows EXE).

## Tizim Haqida

Bu dastur maktab kameralaridan yuzlarni topib, markaziy serverga yuboradi. Internet yo'q bo'lganda lokal tanish amalga oshiriladi.

### Arxitektura: B+ (To'liq)

```
[Kamera] → [YuNet: Yuz topish] → [Sifat filtri] → [Kesish]
                                                      ↓
                                    ┌─────────────────┴─────────────────┐
                                    ↓                                   ↓
                            Internet BOR                         Internet YO'Q
                                    ↓                                   ↓
                          [Markazga POST]                    [SFace: Lokal tanish]
                                    ↓                                   ↓
                          [Server natijasi]                     [Navbatga saqlash]
                                                                        ↓
                                                          Internet tiklandi
                                                                        ↓
                                                              [FIFO yuborish]
```

## Tezkor Boshlash

### Talablar

- Windows 10/11 (64-bit)
- Python 3.11
- 4+ GB RAM
- Kameralar (RTSP)

### O'rnatish

```bash
# Virtual muhit yaratish
python -m venv venv
venv\Scripts\activate

# Bog'liqliklarni o'rnatish
pip install -r requirements.txt

# ONNX modellarni tayyorlash (OpenCV Zoo dan yuklaydi)
python download_models.py
```

### Ishga tushirish

```bash
# Oddiy rejim
python main.py

# Debug rejim
python main.py --debug

# Tray ilovasi bilan
python main.py --tray

# Windows Service sifatida
python service.py install
python service.py start
```

## Loyiha Tuzilmasi

```
school_agent/
├── main.py                 # Kirish nuqtasi, orkestrator
├── service.py              # Windows Service wrapper
├── config/
│   ├── config_manager.py   # Config o'qish/shifrlash
│   └── config.schema.json  # Config validatsiya sxemasi
├── camera/
│   ├── connector.py        # RTSP ulanish, auto-reconnect
│   └── frame_sampler.py    # Kadr chastotasi, motion-trigger
├── detection/
│   ├── face_detector.py    # YuNet (ONNX)
│   ├── quality_filter.py   # Blur/o'lcham/poza filtri
│   └── cropper.py          # Kesish + JPEG + metadata
├── recognition/
│   ├── offline_sface.py    # SFace embedding (offline)
│   └── local_db.py         # Shifrlangan lokal vektor baza
├── queue/
│   └── local_queue.py      # SQLite persist-queue
├── network/
│   ├── api_client.py       # Markaz API (httpx, JWT)
│   ├── net_monitor.py      # Internet holati kuzatuvi
│   └── sync_manager.py     # Online/offline rejim boshqaruvi
├── updater/
│   └── auto_updater.py     # Versiya tekshirish + yangilash
├── tray/
│   └── tray_app.py         # System tray indikatori
├── utils/
│   ├── logger.py           # Rotatsiyali fayl log
│   └── crypto.py           # Config/baza shifrlash (AES)
├── assets/
│   ├── models/             # YuNet.onnx, SFace.onnx
│   └── icons/              # Tray ikonlari
├── tests/                  # Pytest unit testlar
├── requirements.txt        # Python dependencies
├── agent.spec              # PyInstaller spec
├── installer.iss           # Inno Setup skripti
└── README.md               # Bu fayl
```

## Konfiguratsiya

`config/config.json` namunasi:

```json
{
  "school_code": "XOR-042",
  "school_name": "42-umumiy o'rta ta'lim maktabi",
  "server_url": "https://monitoring.xorazm.uz",
  "auth": {
    "client_id": "your_client_id",
    "client_secret": "your_client_secret"
  },
  "cameras": [
    {
      "id": "cam-1",
      "name": "Asosiy kirish",
      "rtsp": "rtsp://user:pass@192.168.1.64:554/Streaming/Channels/101"
    }
  ],
  "sampling": { "fps": 2, "motion_boost_fps": 5 },
  "quality": { "min_face_px": 80, "max_blur": 100, "max_yaw_deg": 35 },
  "upload": { "batch_size": 25, "max_retry": 5 },
  "queue": { "retention_days": 7, "max_disk_gb": 20 },
  "offline": { "enabled": true, "match_threshold": 0.55 }
}
```

## Modellarni tayyorlash

ONNX modellari **o'qitilmaydi** — OpenCV Zoo'dan tayyor holda olinadi va
Git repozitoriyga qo'shilmaydi (`.gitignore`: `assets/models/*.onnx`).
Har build dan **oldin** quyidagini ishga tushiring:

```bash
python download_models.py
```

| Model | Vazifa | Hajm | Tekshiruv |
|-------|--------|------|-----------|
| `face_detection_yunet_2023mar.onnx` | Yuz topish | ~230 KB | SHA-256 (majburiy) |
| `face_recognition_sface_2021dec.onnx` | Yuz tanish | ~37 MB | Hajm |

Skript: fayl mavjud va to'g'ri bo'lsa qayta yuklamaydi; YuNet SHA-256 mos
kelmasa aniq xato bilan `exit(1)`. Modellar `agent.spec` orqali EXE ichiga
qadoqlanadi — maktab kompyuterida internet talab qilinmaydi.

## EXE Qurish

> **Avval modellarni tayyorlang** (yuqoriga qarang) yoki `python build.py`
> ishlating — u `download_models.py` ni avtomatik chaqiradi.

### 1. PyInstaller bilan

```bash
# EXE yaratish
pyinstaller agent.spec

# Natija: dist/school_agent/SchoolAgent.exe
```

### 2. Inno Setup bilan o'rnatuvchi

```bash
# Inno Setup Compiler
iscc installer.iss

# Natija: Output/SchoolAgentSetup.exe
```

## Testlar

```bash
# Barcha testlar
pytest tests/ -v

# Coverage bilan
pytest tests/ -v --cov=school_agent

# Alohida test fayl
pytest tests/test_quality_filter.py -v
```

## API Endpoints (Markaziy Server)

| Endpoint | Metod | Tavsif |
|----------|-------|--------|
| `/api/v1/auth/token` | POST | JWT token olish |
| `/api/v1/faces` | POST | Yuzlarni batch yuborish |
| `/api/v1/sync/persons/{school_code}` | GET | Vektor bazani sinxronlash |
| `/api/v1/agent/version` | GET | Versiya tekshirish |
| `/health` | HEAD | Internet holati tekshirish |

## Texnik Xususiyatlar

| Parametr | Qiymat |
|----------|--------|
| Python versiyasi | 3.11 |
| OpenCV versiyasi | 4.10+ |
| Yuz topish modeli | YuNet (ONNX) |
| Yuz tanish modeli | SFace (ONNX) |
| Shifrlash | AES-256 (Fernet) + DPAPI |
| Minimal RAM | 4 GB |
| Kamera qo'llab-quvvatlash | 1-8 ta (RTSP) |

## Muallif

Xorazm viloyati Hokimligi
Raqamlashtirish va sun'iy intellektni rivojlantirish bo'limi
2024-2026

## Litsenziya

Maxfiy - faqat ichki foydalanish uchun.
