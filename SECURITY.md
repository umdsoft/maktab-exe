# Maktab Agent — Xavfsizlik hisoboti (v2.0)

## Threat model

**Aktiv aktorlar:**
- Lokal foydalanuvchi (boshqa Windows user shu mashinada)
- Tarmoq hujumchisi (Wi-Fi MITM, ARP spoof)
- Yarim ishonchli markaziy server (data leak, log)
- Disk o'g'irlash (HDD/SSD steal, Windows Reset)
- Server kompromitatsiya (markaz hacked)

**Himoyalanadigan data:**
- Bolalar yuz biometrik vektorlari
- Bolalar yuz JPEG rasmlari (PII)
- RTSP kamera credentials
- Admin parol
- Server JWT tokenlar

## Joriy himoya choralari (v2.0)

| Kategoriya | Choralar | Status |
|---|---|---|
| **Crypto** | | |
| Parol hash | PBKDF2-HMAC-SHA256, 600k iteratsiya (NIST 2024) | ✅ |
| Fayl shifrlash | Fernet (AES-128-CBC + HMAC-SHA256) | ✅ |
| Kalit himoya | Windows DPAPI (CurrentUser + UI_FORBIDDEN) | ✅ |
| TLS verify | httpx verify=True | ✅ |
| TLS pinning | — | ⏳ Kelajak |
| **PII at-rest** | | |
| Vector DB | Fernet shifrlangan blob (per-row) | ✅ |
| JPEG queue | Disk fayllar Fernet shifrlangan | ✅ |
| Photo storage | Fernet shifrlangan (transparent encrypt/decrypt) | ✅ |
| Log file | Sensitive filter (JWT/secret redaction) | ✅ |
| **Auth & access** | | |
| Local web UI | Session login (parol hash, default `admin123` ogohlantirish) | ✅ |
| CSRF | Per-session token, X-CSRF-Token header | ✅ |
| Rate limit | In-memory sliding window (login: 10/min) | ✅ |
| HTTP headers | nosniff, XFO=DENY, CSP, Referrer-Policy | ✅ |
| Open redirect | next= parametr ichki path tekshiruvi | ✅ |
| **Input validation** | | |
| Config path traversal | `..` va NULL bayt rad | ✅ |
| Photo upload path | symlink + traversal + ichki katalog | ✅ |
| File extension | .jpg/.jpeg/.png/.bmp faqat | ✅ |
| File size limit | 8 MB photo, 200 MB update ZIP | ✅ |
| **Subprocess** | | |
| shell=True | Olib tashlandi | ✅ |
| Full executable path | `sc.exe`, `System32\sc.exe` | ✅ |
| **Update verification** | | |
| Hash on-the-fly | Stream + SHA256, yomon ZIP diskka tushmaydi | ✅ |
| Signature check | Server bergan hash bilan | ✅ |

## Ma'lum cheklovlar (qabul qilingan riskar)

| Risk | Sabab | Mitigation |
|---|---|---|
| TLS pinning yo'q | Markaziy server sertifikati CA orqali | TLS verify=True (default CA store) |
| Rate limiter in-memory | Singleton, restart da tozalaydi | DoS himoyasi qisqa muddatli yetadi |
| HTTP-only (lokal) | localhost, Cookie HTTPS talab qilmaydi | SESSION_COOKIE_SECURE=False (localhost) |
| Default parol `admin123` | Birinchi setup uchun | Sozlamalar UI da o'zgartirish kerak (warning log) |
| Process memory dump | Cache vektorlari plaintext RAM da | OS-level protection (crash dump o'chirish) |

## Eski tuzatilgan zaifliklar (v1 → v2)

| ID | Zaiflik | Status |
|---|---|---|
| V1-001 | `asyncio.run()` per face (DoS-like resource exhaustion) | ✅ Hal qilindi |
| V1-002 | `config_path` validatsiyasi yo'q (path traversal) | ✅ Bloklandi |
| V1-003 | Photo upload symlink/traversal mumkin | ✅ Bloklandi |
| V1-004 | DPAPI flags=0 (scope noaniq) | ✅ Explicit UI_FORBIDDEN |
| V1-005 | PBKDF2 100k iteratsiya (zaif) | ✅ 600k |
| V1-006 | JWT loglarda plaintext bo'lishi mumkin | ✅ Sensitive filter |
| V1-007 | Update ZIP signature dan oldin diskka yoziladi | ✅ Stream + hash on-the-fly |
| V1-008 | `subprocess.run(shell=True)` | ✅ List args + full path |
| V1-009 | Web UI hech qanday auth yo'q | ✅ Session login |
| V1-010 | CSRF himoyasi yo'q | ✅ Per-session token |
| V1-011 | Rate limit yo'q (login DoS) | ✅ In-memory sliding window |
| V1-012 | JPEG queue BLOB shifrlanmagan | ✅ Disk Fernet |
| V1-013 | Photo storage shifrlanmagan | ✅ Transparent encryption |
| V1-014 | MJPEG har viewer uchun yangi RTSP (kamera DoS) | ✅ FrameBus shared |

## Disclosure

Xavfsizlik muammosini topgan bo'lsangiz:
- Email: raqamlashtirish@xorazm.uz
- Hech qachon public issue ochmang!
- 90 kun ichida javob beriladi
