# Maktab Agent — Arxitektura (v2.x)

> Versiya yagona manbadan: `school_agent/__init__.py` → `__version__`
> (kod va diagnostika shundan o'qiydi). Bu hujjat v2.x konkurrensiya
> modelini tasvirlaydi: shared event loop + (≥2 kamera) DetectorPool +
> MultiCameraPipeline.

## Yuqori bosqich ko'rinish

```
┌──────────────────────────────────────────────────────────────────┐
│                     SchoolAgent (main.py)                         │
│                                                                    │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │  Capture Threads (per kamera, RTSP I/O bound)               │ │
│  │  CameraConnector → ring queue → FrameBus.publish()          │ │
│  └─────────────────┬──────────────────────────────┬────────────┘ │
│                    │                              │              │
│                    ▼                              ▼              │
│  ┌─────────────────────────────────┐  ┌──────────────────────┐  │
│  │   Main Loop Thread (GIL)        │  │  FrameBus (singleton)│  │
│  │   - frame poll                  │  │  Condition.notify    │  │
│  │   - YuNet detect                │  │  pub/sub kanal       │  │
│  │   - Quality filter              │  │                      │  │
│  │   - Cropper + JPEG              │  └─────────┬────────────┘  │
│  │   - _submit_async()             │            │               │
│  └────────────┬────────────────────┘            │               │
│               │ fire-and-forget                  │               │
│               │ (backpressure semaphore)         │               │
│               ▼                                  │               │
│  ┌─────────────────────────────────────────┐    │               │
│  │  SHARED AsyncIO Event Loop (1 thread)   │    │               │
│  │                                          │    │               │
│  │   sync_manager.process_face()           │    │               │
│  │     ├─ ONLINE: api_client.upload        │    │               │
│  │     └─ OFFLINE: SFace + queue.push      │    │               │
│  │                                          │    │               │
│  │   net_monitor (async task)              │    │               │
│  │   sync_manager._sync_queue (FIFO)       │    │               │
│  └─────────────────────────────────────────┘    │               │
│                                                  │               │
│  ┌─────────────────────────────────────────┐    │               │
│  │  StatsLogger thread (har 30s)           │    │               │
│  │  Watchdog thread (RAM/disk monitoring)  │    │               │
│  └─────────────────────────────────────────┘    │               │
└──────────────────────────────────────────────────┼───────────────┘
                                                    │
┌──────────────────────────────────────────────────▼───────────────┐
│  Flask Web UI (run_app.py — alohida thread)                       │
│                                                                     │
│  • /login (auth: PBKDF2 600k, sessiya)                            │
│  • /api/* (CSRF + rate limit)                                     │
│  • /api/cameras/<id>/stream → FrameBus.subscribe()                │
│  • /api/metrics → MetricsRegistry.get_all()                       │
│  • Dashboard real-time (5s polling)                               │
└────────────────────────────────────────────────────────────────────┘
```

## Konkurrensiya modeli

| Komponent | Tip | Maqsad |
|---|---|---|
| Capture (per kamera) | thread (sync) | RTSP I/O |
| Main loop | thread (sync) | Detect + crop (GIL) |
| Shared event loop | 1 thread | Barcha async (upload, queue, net) |
| StatsLogger | thread (daemon) | Davriy statistika |
| Watchdog | thread (daemon) | RAM/disk monitoring |
| Flask | thread (daemon) | Web UI |

**Asosiy printsip:** har bir yuz uchun `asyncio.run()` — YO'Q. Yagona persistent event loop'ga `run_coroutine_threadsafe` orqali submit.

## Ma'lumot oqimi (yuz hayot tsikli)

```
[RTSP Camera]
     │
     ▼
[CameraConnector] ──publish──▶ [FrameBus] ──subscribe──▶ [Web MJPEG]
     │
     ▼  Queue(maxsize=30, drop-oldest)
[Main Loop.get_frame()]
     │
     ▼
[FrameSampler.should_process()] (FPS + motion)
     │
     ▼
[FaceDetector.detect()]  ← downscale max 640px
     │
     ▼ (yuzlar ro'yxati)
[QualityFilter.check()] (blur, pose, size)
     │
     ▼ (sifatli yuzlar)
[FaceCropper.crop()] → JPEG bytes + metadata
     │
     ▼
[_submit_async()] ← backpressure semaphore (max 50)
     │
     ▼ (shared event loop)
[SyncManager.process_face()]
     │
     ├─ ONLINE:  [APIClient.upload_faces()]
     │              │
     │              ▼
     │           Markaziy server (TLS)
     │
     └─ OFFLINE: [OfflineSFace.recognize()]
                    │
                    ▼
                 [LocalQueue.push()] ← Fernet shifrlash → disk fayl
                    (data/queue_jpegs/YYYY-MM-DD/<uuid>.enc)
                    │
                    ▼ (internet tiklanganda)
                 [SyncManager._sync_queue()] FIFO yuborish
```

## Storage Layout

```
school_agent/
├── data/
│   ├── agent.key                 ← DPAPI shifrlangan Fernet kalit
│   ├── auth.dat                  ← admin parol hash (Fernet)
│   ├── session.key               ← Flask session secret
│   ├── queue.db                  ← navbat metadata (BLOB siz)
│   ├── local_vectors.db          ← shifrlangan vektorlar (Fernet)
│   ├── school.db                 ← maktab ma'lumotlari (oddiy SQLite)
│   ├── photos/                   ← o'quvchi/o'qituvchi rasmlari (Fernet shifrlangan)
│   │   ├── 1.jpg, 2.jpg, ...
│   │   └── t1.jpg, t2.jpg, ...
│   └── queue_jpegs/              ← yuz JPEG fayllar (Fernet shifrlangan)
│       └── 2026-05-28/
│           ├── <uuid1>.enc
│           └── <uuid2>.enc
└── logs/
    └── agent.log                 ← rotatsiyali (10MB × 5), JWT/secret redacted
```

## Crypto choices

| Komponent | Algoritm | Iteratsiya/Key |
|---|---|---|
| Fayl shifrlash | Fernet (AES-128-CBC + HMAC-SHA256) | DPAPI bilan kalit |
| Parol hash | PBKDF2-HMAC-SHA256 | 600 000 (NIST 2024) |
| DPAPI scope | CurrentUser + UI_FORBIDDEN | Service-safe |
| CSRF token | secrets.token_urlsafe(32) | Per session |
| Session secret | secrets.token_bytes(32) | Disk fayl |
| TLS | httpx (verify=True, http2) | OS sertifikatlar |

## Backpressure va observability

| Daraja | Mexanizm | Action |
|---|---|---|
| Frame queue (per kamera) | Queue(maxsize=30) | drop-oldest |
| Async tasks | Semaphore (max 50) | drop + log + counter |
| RAM > 80% | Watchdog callback | MAX_INFLIGHT yarmiga |
| Disk > 90% | Watchdog callback | Queue cleanup |
| Task crash | TaskSupervisor | 3 restart/60s, keyin to'xtaydi |

## Quvurli pipeline (AMALGA OSHIRILGAN — v2.4)

Multi-camera pipeline endi mavjud va **≥2 kamera** bo'lganda avtomatik
yoqiladi (`core/pipeline.py` + `core/detector_pool.py`). 1 kamera yoki
pipeline xatosida legacy `_main_loop`ga fallback bo'ladi
(`runtime.pipeline_enabled` config bilan boshqariladi).

```
[Capture thread] → asyncio.Queue(bounded, drop-oldest)
       → [DetectorPool: N parallel ONNX worker] → quality → crop
       → on_face_ready (backpressure) → SyncManager.process_face
```

Har kamera mustaqil asyncio task'da — birovi blok bo'lsa boshqalari
ta'sirsiz davom etadi. Detect parallel (pool), shuning uchun 10-12
kamera ham real-time ishlay oladi.
