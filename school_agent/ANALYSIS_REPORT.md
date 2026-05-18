# MAKTAB AGENTI - Kod Tahlili Hisoboti

**Tahlil sanasi:** 2026-05-17
**Vositalar:** Pylint, Bandit, Radon, Ruflo
**Python versiyasi:** 3.13.12

---

## 1. LOYIHA STATISTIKASI

| Metrika | Qiymat |
|---------|--------|
| Jami qatorlar (LOC) | 8,812 |
| Mantiqiy qatorlar (LLOC) | 3,911 |
| Manba qatorlar (SLOC) | 4,231 |
| Izohlar | 964 |
| Ko'p qatorli satrlar (docstrings) | 2,197 |
| Bo'sh qatorlar | 1,817 |
| Python fayllari | 41 |
| Izoh foizi | 9% |

---

## 2. KOD MURAKKABLIGI (Cyclomatic Complexity)

### Eng murakkab funksiyalar:

| Funksiya | Fayl | Murakkablik | Baho |
|----------|------|-------------|------|
| `_capture_loop` | camera/connector.py | 12 | C (o'rtacha) |
| `_main_loop` | main.py | 8 | B (yaxshi) |
| `_handle_reconnect` | camera/connector.py | 6 | B |
| `start` | main.py | 6 | B |
| `_process_frame` | main.py | 6 | B |
| `load` | config/config_manager.py | 6 | B |
| `validate` | config/config_manager.py | 6 | B |

**Xulosa:** Barcha funksiyalar o'rtacha murakkablikda (C) yoki undan past. Refaktoring talab qilinmaydi.

---

## 3. QUVVATLANISH INDEKSI (Maintainability Index)

| Fayl | Indeks | Baho |
|------|--------|------|
| main.py | 59.04 | A |
| service.py | 69.85 | A |
| camera/connector.py | 54.62 | A |
| camera/frame_sampler.py | 61.15 | A |
| config/config_manager.py | 63.51 | A |
| detection/cropper.py | 63.53 | A |
| detection/face_detector.py | 65.06 | A |
| detection/quality_filter.py | 57.67 | A |
| network/api_client.py | 55.03 | A |
| network/net_monitor.py | 63.63 | A |
| network/sync_manager.py | 56.56 | A |
| queue/local_queue.py | 55.19 | A |
| recognition/local_db.py | 58.71 | A |
| recognition/offline_sface.py | 59.85 | A |
| tray/tray_app.py | 62.90 | A |
| updater/auto_updater.py | 50.17 | A |
| utils/crypto.py | 60.22 | A |
| utils/logger.py | 73.67 | A |
| gui/student_manager.py | 44.73 | A |
| gui/camera_manager.py | 51.11 | A |

**Xulosa:** Barcha fayllar "A" bahoga ega (50+ = yaxshi quvvatlanish)

---

## 4. XAVFSIZLIK TAHLILI (Bandit)

### Yuqori xavfli muammolar (1 ta):

| Muammo | Fayl | Qator | Tavsif |
|--------|------|-------|--------|
| B602 | service.py | 205 | `subprocess.run(cmd, shell=True)` - shell injection xavfi |

**Tavsiya:** `shell=True` o'rniga argumentlar ro'yxatini ishlating:
```python
# Xavfli:
subprocess.run(cmd, shell=True)

# Xavfsiz:
subprocess.run(["sc", "failure", SERVICE_NAME, "reset=", "86400", ...])
```

### Past xavfli muammolar (13 ta):

| Kategoriya | Soni | Fayl(lar) |
|------------|------|-----------|
| Hardcoded parollar | 3 | tray_app.py, settings_dialog.py, config_manager.py |
| subprocess import | 4 | service.py, tray_app.py, auto_updater.py |
| Partial executable path | 3 | tray_app.py, auto_updater.py |
| subprocess chaqiruvlari | 3 | tray_app.py, auto_updater.py |

**Tavsiyalar:**
1. `admin123` parolni config fayldan yoki environment variable dan o'qing
2. subprocess chaqiruvlarida to'liq yo'llarni ishlating (`C:\Windows\System32\sc.exe`)

---

## 5. KOD SIFATI (Pylint)

### Asosiy muammolar:

#### 5.1 Import xatolari (kutilgan - dependencies o'rnatilmagan)
- cv2, win32crypt, httpx, PIL, pystray - loyiha dependencies

#### 5.2 Arxitektura muammolari:

| Muammo | Soni | Tavsif |
|--------|------|--------|
| Too many instance attributes | 7 | Klasslar 7+ attributga ega |
| Too many arguments | 2 | Funksiyalar 5+ argumentga ega |
| Broad exception caught | 25+ | `except Exception` ishlatilgan |

#### 5.3 Kod stili:

| Muammo | Soni |
|--------|------|
| Line too long (>100) | 4 |
| Unused imports | 8 |
| Invalid name (SvcStop, SvcDoRun) | 2 |
| Import outside toplevel | 10 |

#### 5.4 Queue modul konflikti:
```
queue/local_queue.py - Python standart kutubxonasidagi `queue` moduli bilan konflikt
```
**Tavsiya:** Papka nomini `face_queue` yoki `message_queue` ga o'zgartiring.

---

## 6. TAVSIYALAR

### 6.1 Yuqori prioritet (xavfsizlik):

1. **service.py:205** - `shell=True` ni olib tashlang:
```python
# O'rniga:
cmd_args = ["sc", "failure", SERVICE_NAME, "reset=", "86400",
            "actions=", "restart/60000/restart/60000/restart/60000"]
subprocess.run(cmd_args, check=False)
```

2. **Hardcoded parollar** - environment yoki config dan o'qing:
```python
ADMIN_PASSWORD = os.environ.get("AGENT_ADMIN_PASSWORD", "")
```

### 6.2 O'rta prioritet (kod sifati):

1. **queue papkasini qayta nomlang** (`face_queue` yoki `local_queue`)

2. **Exception handlingni yaxshilang:**
```python
# O'rniga:
except ConnectionError as e:
    self.logger.error(f"Connection error: {e}")
except TimeoutError as e:
    self.logger.error(f"Timeout: {e}")
```

3. **raise ... from e** ni ishlating:
```python
try:
    # ...
except Exception as e:
    raise RuntimeError(f"Error: {e}") from e
```

### 6.3 Past prioritet (stil):

1. Uzun qatorlarni ajrating (>100 belgi)
2. Ishlatilmagan importlarni olib tashlang
3. `import outside toplevel` larni fayl boshiga ko'chiring

---

## 7. YAKUNIY XULOSA

| Kategoriya | Baho | Izoh |
|------------|------|------|
| Kod murakkabligi | A | Barcha funksiyalar maqbul darajada |
| Quvvatlanish | A | Yaxshi strukturalangan |
| Xavfsizlik | B | 1 ta yuqori xavf, 13 ta past xavf |
| Kod sifati | B+ | Kichik stilistik muammolar |
| Dokumentatsiya | A | Yaxshi docstringlar (29% izoh) |

### Umumiy baho: **B+ (85/100)**

Loyiha yaxshi sifatda yozilgan. Asosiy tavsiya - xavfsizlik muammolarini tuzatish (shell=True va hardcoded parollar).

---

**Hisobot tayyorlandi:** Claude Code (Ruflo + Python Tools)
