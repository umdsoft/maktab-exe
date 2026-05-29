# 📡 API Reference — Maktab Agent v2.3

**Base URL:** `http://127.0.0.1:<port>` (port `run_app.py` start'da random)
**Auth:** Session cookie (login → cookie); CSRF token state-changing endpoints uchun
**Format:** JSON

---

## 🔐 Authentication

### `POST /login`
Form-encoded: `password=...`
Default parol: `admin123` (zudlik bilan o'zgartirilishi shart)

### `POST /api/change-password`
```json
{
  "current_password": "old",
  "new_password": "min8chars",
  "confirm_password": "min8chars"
}
```

### `GET /api/csrf-token`
Response: `{"csrf_token": "..."}`

### `POST /logout`

---

## 🏫 School Management

### Classrooms
- `GET /api/classrooms` — ro'yxat
- `POST /api/classrooms` — yaratish `{name, floor?, capacity?, teacher_id?}`
- `PUT /api/classrooms/<id>` — yangilash
- `DELETE /api/classrooms/<id>` — o'chirish
- `GET /classroom/<id>` — HTML detail sahifa

### Cameras
- `POST /api/classrooms/<cid>/cameras` — yaratish `{name, rtsp}`
- `PUT /api/cameras/<id>` — yangilash
- `DELETE /api/cameras/<id>` — o'chirish
- `GET /api/cameras/<id>/stream` — MJPEG jonli oqim

### Students
- `POST /api/classrooms/<cid>/students` — yaratish `{full_name, phone?, mahalla?, gender?, birth_date?}`
- `PUT /api/students/<id>` — yangilash
- `DELETE /api/students/<id>` — oddiy o'chirish
- `DELETE /api/students/<id>/erase` — **GDPR right-to-erasure** (barcha data + photo + vector + audit)
- `PUT /api/students/<id>/attendance` — davomat belgilash
- `POST /api/students/<id>/photo` — rasm yuklash (multipart, max 8 MB)
- `GET /api/students/<id>/photo` — rasm ko'rsatish

### Teachers
Xuddi students bilan: `POST/PUT/DELETE /api/teachers[/<id>]`, `[POST|GET] /api/teachers/<id>/photo`

### Settings
- `GET /` — dashboard
- `PUT /api/settings` — maktab sozlamalari (school_name, school_code, district, ...)

---

## 🛡️ Compliance (Consent Management) — v2.3 yangi

### `POST /api/consents`
```json
{
  "scope": "school",        // yoki "student"
  "scope_id": "XOR-042",    // school_code yoki student_id
  "consent_type": "biometric",  // "biometric" | "photo" | "attendance"
  "holder": "Director Aliyev F.I.O",
  "expires_at": "2027-05-28T00:00:00Z"  // ixtiyoriy
}
```

### `GET /api/consents`
Aktiv roziliklar ro'yxati.

### `DELETE /api/consents/<scope>/<scope_id>/<consent_type>`
Rozilikni bekor qilish.

### `GET /api/consents/<scope>/<scope_id>/<consent_type>/active`
Response: `{"data": {"active": true|false}}`

**Muhim:** Agent `sync_manager.process_face()` ichida `is_consent_active("school", school_code, "biometric")` tekshiradi. **Rozilik yo'q bo'lsa, rasm uploadi rad qilinadi.**

---

## 💾 Admin / Operations — v2.3 yangi

### `POST /api/admin/backup`
Backup ZIP yaratish.
```json
{"school_code": "XOR-042", "include_queue": false}
```
Response:
```json
{
  "data": {
    "file": "backup_XOR-042_20260528_120000.zip",
    "sha256": "abc...",
    "file_count": 5,
    "total_bytes": 12345
  }
}
```

### `GET /api/admin/backups`
Mavjud backup fayllar ro'yxati.

### `POST /api/admin/restore`
Backup'dan tiklash (path traversal himoyasi bilan).
```json
{
  "file": "backup_XOR-042_20260528_120000.zip",
  "verify_hash": "abc..."  // ixtiyoriy
}
```

### `POST /api/admin/rotate-key`
DPAPI kalit rotatsiyasi (MultiFernet — eski data dekriptlanadi).

### `POST /api/admin/migrate-pii`
Eski plaintext PII (phone, birth_date) → encrypted.
Query: `?dry_run=1` — faqat hisob.

### `POST /api/admin/reload-config`
Config hot-reload (restart kerak emas). SIGHUP/SIGBREAK signal bilan ham.

---

## 📊 Observability

### `GET /api/metrics`
JSON metrika — uptime, system (psutil), agent (in-flight, drop), queue, frame_bus, watchdog, supervisor.

### `GET /api/admin/diagnostics`
Operator UX — agent + system + cameras + queue + async_tasks + watchdog hammasi bitta JSON'da.

---

## 🔧 Headers (har javobda)

- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Referrer-Policy: strict-origin-when-cross-origin`
- `Permissions-Policy: geolocation=(), microphone=(), camera=()`
- `Content-Security-Policy: ...`

---

## 🔐 Auth flow

```
1. GET / → 302 /login
2. POST /login form-encoded password
3. Set-Cookie session
4. Default parol bilan kirsa → 302 /change-password (majburiy)
5. GET /api/csrf-token → JS uchun token
6. POST/PUT/DELETE — X-CSRF-Token header bilan
```

**Account lockout:** 5 ta xato → 5 daq blok
**Rate limit:** login 10/min, default 60/min

---

## 🔑 Env Variables

| Variable | Default | Maqsad |
|---|---|---|
| `AGENT_LOG_JSON` | (empty) | `1` — JSON structured log file |
| `AGENT_ADMIN_PASSWORD` | (empty) | Birinchi run'da default parol o'rniga |
| `AGENT_PII_FIELDS` | `phone,birth_date` | Shifrlanadigan PII maydonlar (vergul bilan) |

---

## 📡 Signals (Unix/Windows)

| Signal | Maqsad |
|---|---|
| `SIGINT` / `SIGTERM` | Graceful shutdown |
| `SIGHUP` (Unix) / `SIGBREAK` (Windows) | Config hot-reload |
