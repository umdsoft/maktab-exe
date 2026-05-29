"""
Flask web ilovasi - sozlamalar interfeysi backend.

Classroom-centric ish oqimi:
    1. Sinfxonalar ro'yxati (kartochkalar)
    2. Sinfxonaga kirish -> o'sha sinfxona kamera va o'quvchilari

Sahifalar:
    GET  /                       - sinfxonalar ro'yxati
    GET  /classroom/<id>         - sinfxona detali

REST API (JSON):
    Sinfxona:
        GET    /api/classrooms
        POST   /api/classrooms
        PUT    /api/classrooms/<id>
        DELETE /api/classrooms/<id>
    Kamera:
        POST   /api/classrooms/<id>/cameras
        PUT    /api/cameras/<id>
        DELETE /api/cameras/<id>
    O'quvchi:
        POST   /api/classrooms/<id>/students
        PUT    /api/students/<id>
        DELETE /api/students/<id>

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import sys
import time
from datetime import date, datetime
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from core.frame_bus import get_frame_bus
from core.metrics import get_metrics
from school.school_repository import WEEKDAYS, SchoolRepository
from utils.audit_log import Events, audit
from utils.logger import get_logger
from web.photo_storage import get_photo_storage
from web.security import install_security


def _audit_actor() -> str:
    """Audit log uchun actor (IP) — helper."""
    return request.remote_addr or "unknown"


def _agent_version() -> str:
    """
    Agent versiyasini YAGONA manbadan (__init__.py: __version__) o'qish.

    Package rejim va script rejim (parent path yo'q) — ikkalasi ham.
    Hardcoded "2.1.0" o'rniga (versiya drift oldini olish).
    """
    try:
        from school_agent import __version__
        return __version__
    except Exception:
        pass
    try:
        import re as _re
        init_txt = (Path(__file__).parent.parent / "__init__.py").read_text(
            encoding="utf-8"
        )
        m = _re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_txt)
        return m.group(1) if m else "unknown"
    except Exception:
        return "unknown"


logger = get_logger(__name__)

# Modul yuklanganda bir marta hisoblanadi (yagona manba)
AGENT_VERSION = _agent_version()

# Default baza yo'li (loyiha data papkasi)
_DATA_DIR = Path(__file__).parent.parent / "data"
_DEFAULT_DB = str(_DATA_DIR / "school.db")
_ALLOWED_PHOTO = {".jpg", ".jpeg", ".png", ".bmp"}
_MAX_PHOTO_BYTES = 8 * 1024 * 1024  # 8 MB


def _json_ok(data=None, **extra):
    """Muvaffaqiyatli JSON javob."""
    payload = {"success": True}
    if data is not None:
        payload["data"] = data
    payload.update(extra)
    return jsonify(payload)


def _json_err(message: str, status: int = 400):
    """Xatolik JSON javob."""
    return jsonify({"success": False, "error": message}), status


def _require_json_fields(*fields):
    """Body'da majburiy maydonlarni tekshiruvchi dekorator."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            body = request.get_json(silent=True) or {}
            missing = [f for f in fields if not str(body.get(f, "")).strip()]
            if missing:
                return _json_err(
                    f"Majburiy maydon(lar) yo'q: {', '.join(missing)}"
                )
            return func(*args, **kwargs)
        return wrapper
    return decorator


# Jonli ko'rinish sozlamalari
_STREAM_FPS = 12               # brauzerga yuboriladigan kadr chastotasi
_STREAM_MAX_SECONDS = 300      # maksimal oqim davomiyligi (resurs himoyasi)
_STREAM_JPEG_QUALITY = 70      # JPEG sifati (tarmoq/CPU balansi)


def _mjpeg_generator(rtsp: str):
    """
    RTSP oqimni MJPEG (multipart) ko'rinishida uzatish.

    YANGI ARXITEKTURA (v2):
        1. Avval FrameBus'dan o'qishga harakat qiladi (agent ishlayotgan bo'lsa)
           — kamera bir marta ochiladi, N ta viewer bittadan oladi.
        2. Agar bus'da bu kamera kadrlari yo'q (agent yo'q yoki sozlamalar UI
           rejim) — fallback: o'zi cv2.VideoCapture ochadi (legacy).

    Args:
        rtsp: RTSP URL

    Yields:
        bytes: multipart JPEG kadr bo'laklari
    """
    import cv2  # lazy import - testlar uchun og'ir bo'lmasin

    from core.frame_bus import get_frame_bus

    encode_params = [cv2.IMWRITE_JPEG_QUALITY, _STREAM_JPEG_QUALITY]
    frame_interval = 1.0 / _STREAM_FPS

    # Avval shared frame bus dan o'qishga urinish (agent ishlayotgan bo'lsa)
    # Q2: get_latest_jpeg — encode bir marta, N viewer bir xil cache'lashtirilgan
    # JPEG'ni oladi (oldin: har viewer alohida encode → 600ms/sec @5 viewer)
    bus = get_frame_bus()
    if bus.get_latest(rtsp) is not None:
        logger.debug("MJPEG: frame_bus rejimi (%s...)", rtsp[:30])
        try:
            last_yielded_version = -1
            start = time.time()
            while time.time() - start < _STREAM_MAX_SECONDS:
                # FrameBus internal version'ga qarab, yangi kadrni kutamiz
                chan = bus._get_or_create_channel(rtsp)
                _frame, _ts, version = chan.get_latest()
                if version == last_yielded_version or _frame is None:
                    # Yangi kadr yo'q — kichik kutish
                    time.sleep(min(frame_interval, 0.1))
                    continue
                # D3 — Adaptive JPEG quality under load
                # Agent in_flight tasklar ko'p bo'lsa, quality pasaytirish
                # (CPU + tarmoq tejash)
                quality = _STREAM_JPEG_QUALITY
                try:
                    agent_stats = get_metrics().get_all().get("agent", {})
                    in_flight = agent_stats.get("in_flight", 0)
                    max_in = agent_stats.get("max_inflight", 50)
                    if max_in and in_flight > max_in * 0.7:
                        quality = max(40, _STREAM_JPEG_QUALITY - 20)  # 70→50
                except Exception:
                    pass
                # Cached JPEG ol (N subscriber bir xil cache'dan)
                jpeg = bus.get_latest_jpeg(rtsp, quality=quality)
                if jpeg is None:
                    time.sleep(frame_interval)
                    continue
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n"
                    + jpeg + b"\r\n"
                )
                last_yielded_version = version
                time.sleep(frame_interval)
        except (GeneratorExit, Exception) as e:  # noqa: B014
            logger.debug("frame_bus MJPEG tugadi: %s", e)
        return

    # Fallback: agent ishlamayapti — direct RTSP (legacy)
    logger.debug(f"MJPEG: legacy direct RTSP ({rtsp[:30]}...)")
    cap = cv2.VideoCapture(rtsp, cv2.CAP_FFMPEG)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    try:
        if not cap.isOpened():
            logger.warning(f"Jonli ko'rinish: kamera ochilmadi ({rtsp[:30]}...)")
            return

        start = time.time()

        while time.time() - start < _STREAM_MAX_SECONDS:
            ok, frame = cap.read()
            if not ok or frame is None:
                break

            ok, buf = cv2.imencode(".jpg", frame, encode_params)
            if not ok:
                continue

            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n"
                + buf.tobytes() + b"\r\n"
            )
            time.sleep(frame_interval)

    except (GeneratorExit, Exception) as e:  # noqa: B014
        logger.debug(f"Jonli ko'rinish tugadi: {e}")
    finally:
        cap.release()


def _try_generate_vector(image_path: Path, person_id: str) -> bool:
    """
    Rasmdan SFace vektor yaratish (modellar mavjud bo'lsa).

    YuNet (aniqlash) + SFace (vektor) ONNX modellari topilsa,
    yuzni aniqlab embedding hosil qiladi va lokal bazaga yozadi.
    Modellar yo'q bo'lsa - jimgina False qaytaradi (rasm baribir saqlanadi).

    Args:
        image_path: Saqlangan rasm yo'li
        person_id: Shaxs identifikatori (o'quvchi kodi)

    Returns:
        bool: Vektor yaratildi
    """
    try:
        models = Path(__file__).parent.parent / "assets" / "models"
        yunet = next(models.glob("*yunet*.onnx"), None)
        sface = next(models.glob("*sface*.onnx"), None)
        if not yunet or not sface:
            return False

        from detection.face_detector import FaceDetector
        from recognition.local_db import LocalDatabase
        from recognition.offline_sface import OfflineSFace

        # Transparent decrypt — shifrlangan yoki plaintext rasm
        img = get_photo_storage().decode_cv2(image_path)
        if img is None:
            return False

        detector = FaceDetector(str(yunet))
        faces = detector.detect(img)
        if not faces:
            return False

        x, y, w, h = faces[0].bbox
        crop = img[max(0, y):y + h, max(0, x):x + w]

        sf = OfflineSFace(str(sface))
        embedding = sf.get_embedding(crop)

        db = LocalDatabase(str(_DATA_DIR / "local_vectors.db"))
        ok = db.upsert(person_id, embedding)
        db.close()
        return ok

    except Exception as e:  # noqa: BLE001
        logger.debug(f"Vektor yaratilmadi: {e}")
        return False


def create_app(db_path: str = _DEFAULT_DB, enable_security: bool = True) -> Flask:
    """
    Flask ilovasini yaratish (app factory).

    Args:
        db_path: SchoolRepository SQLite fayli yo'li
        enable_security: True — auth + CSRF + rate limit + headers o'rnatish.
                         False — testlar uchun (auth siz).

    Returns:
        Flask: Sozlangan ilova
    """
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )

    repo = SchoolRepository(db_path)
    app.config["REPO"] = repo

    # ConsentManager (S2.W6) — biometrik ma'lumotlar uchun rozilik
    # Bir DB faylda saqlanadi (data/consents.db)
    consent_db = str(Path(db_path).parent / "consents.db")
    from school.consent_manager import ConsentManager
    consent_mgr = ConsentManager(consent_db)
    app.config["CONSENT"] = consent_mgr

    # BackupManager (S2.W7) — disaster recovery
    from utils.backup_manager import BackupManager
    backup_mgr = BackupManager(Path(db_path).parent)
    app.config["BACKUP"] = backup_mgr

    # Rasm papkasi - baza yonida (testlar izolyatsiyasi uchun)
    # `.resolve()` symlink/`..` himoyasi — _safe_photo_path() shuni asos qiladi
    photo_dir = (Path(db_path).parent / "photos").resolve()
    photo_dir.mkdir(parents=True, exist_ok=True)
    _safe_root = photo_dir  # closure uchun lokal

    # Xavfsizlik o'rnatish — Sessiya 3 yangiligi.
    # Test rejimida (enable_security=False) o'tkazib yuboriladi.
    if enable_security:
        data_dir = str(Path(db_path).parent)
        try:
            install_security(app, data_dir)
        except Exception as e:
            logger.error(f"Xavfsizlik o'rnatilmadi: {e}")

    # Metrika provider — frame_bus stats
    metrics = get_metrics()
    metrics.register_provider("frame_bus", lambda: get_frame_bus().get_all_stats())

    def _safe_photo_path(filename: str) -> Path | None:
        """
        Xavfsiz photo path yaratish.

        - `..` taqiqlangan
        - Symlink orqali tashqariga chiqish taqiqlangan
        - `photo_dir` ichida ekanligi tasdiqlangan

        Args:
            filename: Toza fayl nomi (masalan, "42.jpg" yoki "t1.jpg")

        Returns:
            Path yoki None: Xavfsiz bo'lsa Path, bo'lmasa None
        """
        # Asosiy xavfsizlik tekshiruvi
        if not filename or ".." in filename or "/" in filename or "\\" in filename:
            return None
        if "\0" in filename:
            return None

        candidate = (_safe_root / filename).resolve()
        # `is_relative_to` Python 3.9+
        try:
            if not candidate.is_relative_to(_safe_root):
                return None
        except AttributeError:
            # Eski Python (kerak emas, lekin defensive)
            if not str(candidate).startswith(str(_safe_root)):
                return None

        # Symlink himoyasi — fayl mavjud bo'lsa, symlink emasligini tekshirish
        if candidate.is_symlink():
            return None

        return candidate

    # =================================================
    # Sahifa route'lari
    # =================================================

    @app.route("/")
    def index():
        """Bosh sahifa - professional dashboard."""
        settings = repo.get_settings()
        district = settings.get("district", "")
        return render_template(
            "dashboard.html",
            settings=settings,
            stats=repo.get_stats(),
            classrooms=repo.list_classrooms(),
            mahallas=repo.list_mahallas(district) if district else [],
            teachers=[t.to_dict() for t in repo.list_teachers()],
        )

    @app.route("/classrooms")
    def classrooms():
        """Sinfxonalar ro'yxati sahifasi."""
        return render_template(
            "classrooms.html",
            classrooms=repo.list_classrooms(),
            teachers=[t.to_dict() for t in repo.list_teachers()],
        )

    @app.route("/teachers")
    def teachers():
        """O'qituvchilar ro'yxati sahifasi."""
        settings = repo.get_settings()
        district = settings.get("district", "")
        return render_template(
            "teachers.html",
            teachers=repo.list_teachers(),
            mahallas=repo.list_mahallas(district) if district else [],
        )

    @app.route("/classroom/<int:cid>")
    def classroom_detail(cid: int):
        """Sinfxona detali - kameralar va o'quvchilar."""
        room = repo.get_classroom(cid)
        if room is None:
            return redirect(url_for("classrooms"))

        # Davomat sanasi (?date=YYYY-MM-DD), default - bugun
        sel_date = (request.args.get("date") or "").strip()
        try:
            sel_date = datetime.strptime(sel_date, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            sel_date = date.today().isoformat()

        cameras = repo.list_cameras(cid)
        students = repo.list_students(cid, sel_date)
        attendance = repo.get_attendance_summary(cid, sel_date)
        district = repo.get_settings().get("district", "")
        mahallas = repo.list_mahallas(district) if district else []
        return render_template(
            "classroom_detail.html",
            room=room,
            cameras=cameras,
            students=students,
            attendance=attendance,
            mahallas=mahallas,
            selected_date=sel_date,
            today=date.today().isoformat(),
        )

    @app.route("/schedules")
    def schedules():
        """Barcha sinflar dars jadvali umumiy ko'rinishi."""
        return render_template(
            "schedules.html",
            summaries=repo.get_schedule_summaries(),
        )

    @app.route("/classroom/<int:cid>/schedule")
    def classroom_schedule(cid: int):
        """Sinf haftalik dars jadvali sahifasi."""
        room = repo.get_classroom(cid)
        if room is None:
            return redirect(url_for("classrooms"))

        lessons = repo.list_lessons(cid)
        # Kun -> darslar (grid uchun)
        by_day = {wd: [] for wd in WEEKDAYS}
        for ls in lessons:
            by_day.setdefault(ls.weekday, []).append(ls)
        return render_template(
            "schedule.html",
            room=room,
            weekdays=WEEKDAYS,
            by_day=by_day,
            lesson_count=len(lessons),
            teachers=[t.to_dict() for t in repo.list_teachers()],
        )

    @app.route("/student/<int:sid>")
    def student_detail(sid: int):
        """O'quvchi to'liq profili (alohida sahifa)."""
        student = repo.get_student(sid)
        if student is None:
            return redirect(url_for("index"))

        room = repo.get_classroom(student.classroom_id)
        district = repo.get_settings().get("district", "")
        return render_template(
            "student_detail.html",
            s=student,
            room=room,
            history=repo.get_student_attendance(sid, 30),
            att_stats=repo.get_student_attendance_stats(sid),
            mahallas=repo.list_mahallas(district) if district else [],
            today=date.today().isoformat(),
        )

    # =================================================
    # REST API - Dashboard / Maktab sozlamalari
    # =================================================

    @app.get("/api/stats")
    def api_stats():
        return _json_ok(repo.get_stats())

    @app.get("/api/settings")
    def api_get_settings():
        return _json_ok(repo.get_settings())

    @app.put("/api/settings")
    @_require_json_fields("school_name", "school_code")
    def api_save_settings():
        from utils.audit_log import audit, Events
        b = request.get_json()
        # D.C24: o'zgargan maydonlarni eski qiymat bilan audit qilish
        old_settings = repo.get_settings()
        ok = repo.save_settings(b)
        if not ok:
            return _json_err("Sozlamalar saqlanmadi", 500)
        # Har bir o'zgarish alohida audit event
        for key, new_val in b.items():
            old_val = old_settings.get(key, "")
            if str(old_val) != str(new_val):
                audit(
                    Events.SETTINGS_UPDATE,
                    actor=request.remote_addr or "unknown",
                    field=key,
                    old_value=str(old_val)[:80],
                    new_value=str(new_val)[:80],
                )
        logger.info("Maktab sozlamalari yangilandi")
        return _json_ok()

    # =================================================
    # REST API - Mahalla (tuman bo'yicha)
    # =================================================

    @app.get("/api/mahallas")
    def api_list_mahallas():
        # district berilmasa - maktab sozlamasidagi tuman
        district = request.args.get("district") \
            or repo.get_settings().get("district", "")
        items = repo.list_mahallas(district) if district else []
        return _json_ok([m.to_dict() for m in items], district=district)

    @app.post("/api/mahallas")
    @_require_json_fields("name")
    def api_add_mahalla():
        b = request.get_json()
        district = (b.get("district")
                    or repo.get_settings().get("district", "")).strip()
        if not district:
            return _json_err(
                "Avval maktab sozlamalarida tumanni belgilang"
            )
        mid = repo.add_mahalla(district, b["name"])
        if mid < 0:
            return _json_err("Mahalla qo'shilmadi (dublikat bo'lishi mumkin)")
        return _json_ok({"id": mid, "district": district})

    @app.delete("/api/mahallas/<int:mid>")
    def api_delete_mahalla(mid: int):
        ok = repo.delete_mahalla(mid)
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    # =================================================
    # REST API - Sinfxona
    # =================================================

    @app.get("/api/classrooms")
    def api_list_classrooms():
        return _json_ok([c.to_dict() for c in repo.list_classrooms()])

    @app.post("/api/classrooms")
    @_require_json_fields("name")
    def api_add_classroom():
        b = request.get_json()
        cid = repo.add_classroom(
            name=b["name"],
            floor=int(b.get("floor", 1)),
            capacity=int(b.get("capacity", 30)),
            teacher_id=b.get("teacher_id"),
        )
        if cid < 0:
            return _json_err("Sinfxona qo'shilmadi", 500)
        logger.info("Sinfxona qo'shildi: %s (id=%d)", b["name"], cid)
        audit(Events.CLASSROOM_CREATE, actor=_audit_actor(),
              classroom_id=cid, name=b["name"])
        return _json_ok({"id": cid})

    @app.put("/api/classrooms/<int:cid>")
    @_require_json_fields("name")
    def api_update_classroom(cid: int):
        b = request.get_json()
        ok = repo.update_classroom(
            cid, b["name"], int(b.get("floor", 1)),
            int(b.get("capacity", 30)), b.get("teacher_id"),
        )
        return _json_ok() if ok else _json_err("Topilmadi yoki o'zgarmadi", 404)

    @app.delete("/api/classrooms/<int:cid>")
    def api_delete_classroom(cid: int):
        ok = repo.delete_classroom(cid)
        if ok:
            audit(Events.CLASSROOM_DELETE, actor=_audit_actor(), classroom_id=cid)
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    # =================================================
    # REST API - Dars jadvali (Lesson)
    # =================================================

    @app.post("/api/classrooms/<int:cid>/lessons")
    @_require_json_fields("weekday", "period", "start_time", "end_time")
    def api_add_lesson(cid: int):
        if repo.get_classroom(cid) is None:
            return _json_err("Sinfxona topilmadi", 404)
        b = request.get_json()
        lid = repo.add_lesson(
            cid, int(b["weekday"]), int(b["period"]),
            b["start_time"], b["end_time"], b.get("subject", ""),
            b.get("teacher_id"),
        )
        if lid < 0:
            return _json_err("Dars qo'shilmadi", 500)
        return _json_ok({"id": lid})

    @app.put("/api/lessons/<int:lid>")
    @_require_json_fields("weekday", "period", "start_time", "end_time")
    def api_update_lesson(lid: int):
        b = request.get_json()
        ok = repo.update_lesson(
            lid, int(b["weekday"]), int(b["period"]),
            b["start_time"], b["end_time"], b.get("subject", ""),
            b.get("teacher_id"),
        )
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.delete("/api/lessons/<int:lid>")
    def api_delete_lesson(lid: int):
        ok = repo.delete_lesson(lid)
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.put("/api/classrooms/<int:cid>/schedule-period")
    def api_set_schedule_period(cid: int):
        if repo.get_classroom(cid) is None:
            return _json_err("Sinfxona topilmadi", 404)
        b = request.get_json(silent=True) or {}
        ok = repo.set_schedule_period(
            cid, b.get("valid_from", ""), b.get("valid_to", "")
        )
        return _json_ok() if ok else _json_err("Saqlanmadi", 500)

    @app.get("/api/classrooms/<int:cid>/recording-windows")
    def api_recording_windows(cid: int):
        """
        Agent uchun: kamera yozib olishi kerak bo'lgan vaqt oynalari.

        ?weekday=N (1=Dushanba..6=Shanba). Berilmasa - bugungi kun.
        """
        if repo.get_classroom(cid) is None:
            return _json_err("Sinfxona topilmadi", 404)
        wd = request.args.get("weekday", type=int)
        if not wd:
            # Python: Monday=0 -> bizning 1=Dushanba
            wd = date.today().weekday() + 1
        windows = repo.get_recording_windows(cid, wd)
        return _json_ok(windows, weekday=wd, count=len(windows))

    # =================================================
    # REST API - Kamera
    # =================================================

    @app.post("/api/classrooms/<int:cid>/cameras")
    @_require_json_fields("name", "rtsp")
    def api_add_camera(cid: int):
        if repo.get_classroom(cid) is None:
            return _json_err("Sinfxona topilmadi", 404)
        b = request.get_json()
        camera_id = repo.add_camera(cid, b["name"], b["rtsp"])
        if camera_id < 0:
            return _json_err("Kamera qo'shilmadi", 500)
        audit(Events.CAMERA_CREATE, actor=_audit_actor(),
              camera_id=camera_id, classroom_id=cid, name=b["name"])
        return _json_ok({"id": camera_id})

    @app.put("/api/cameras/<int:camera_id>")
    @_require_json_fields("name", "rtsp")
    def api_update_camera(camera_id: int):
        b = request.get_json()
        ok = repo.update_camera(camera_id, b["name"], b["rtsp"])
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.delete("/api/cameras/<int:camera_id>")
    def api_delete_camera(camera_id: int):
        ok = repo.delete_camera(camera_id)
        if ok:
            audit(Events.CAMERA_DELETE, actor=_audit_actor(), camera_id=camera_id)
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.get("/api/cameras/<int:camera_id>/stream")
    def api_camera_stream(camera_id: int):
        """Kameraning jonli MJPEG oqimi (Live ko'rinish)."""
        cam = repo.get_camera(camera_id)
        if cam is None:
            abort(404)
        return Response(
            _mjpeg_generator(cam.rtsp),
            mimetype="multipart/x-mixed-replace; boundary=frame",
        )

    # =================================================
    # REST API - O'quvchi
    # =================================================

    @app.post("/api/classrooms/<int:cid>/students")
    @_require_json_fields("full_name")
    def api_add_student(cid: int):
        if repo.get_classroom(cid) is None:
            return _json_err("Sinfxona topilmadi", 404)
        b = request.get_json()
        # Kod avtomatik (tuman+maktab+id) - student_code berilmaydi
        sid = repo.add_student(
            cid, b["full_name"],
            phone=b.get("phone", ""),
            mahalla=b.get("mahalla", ""),
            gender=b.get("gender", ""),
            birth_date=b.get("birth_date", ""),
        )
        if sid < 0:
            return _json_err("O'quvchi qo'shilmadi", 500)
        student = repo.get_student(sid)
        audit(Events.STUDENT_CREATE, actor=_audit_actor(),
              student_id=sid, classroom_id=cid,
              student_code=student.student_code if student else "")
        return _json_ok({
            "id": sid,
            "student_code": student.student_code if student else "",
        })

    @app.put("/api/students/<int:sid>")
    @_require_json_fields("student_code", "full_name")
    def api_update_student(sid: int):
        b = request.get_json()
        ok = repo.update_student(
            sid, b["student_code"], b["full_name"],
            b.get("phone", ""), b.get("mahalla", ""),
            b.get("gender", ""), b.get("birth_date", ""),
        )
        if ok:
            audit(Events.STUDENT_UPDATE, actor=_audit_actor(),
                  student_id=sid, student_code=b["student_code"])
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.delete("/api/students/<int:sid>")
    def api_delete_student(sid: int):
        ok = repo.delete_student(sid)
        if ok:
            audit(Events.STUDENT_DELETE, actor=_audit_actor(), student_id=sid)
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.delete("/api/students/<int:sid>/erase")
    def api_erase_student(sid: int):
        """
        Right-to-erasure (E.C25) — o'quvchining barcha biometrik
        ma'lumotlarini o'chirish (GDPR-like).

        O'chiriladi: DB row, davomat, photo fayl, lokal vektor.
        Audit log'ga forensic proof yoziladi.

        Body: {"reason": "Ota-ona so'rovi 2026-05-28"}
        """
        body = request.get_json(silent=True) or {}
        reason = body.get("reason", "")
        result = repo.erase_student_data(sid, reason=reason)
        if result.get("success"):
            return _json_ok(result)
        return _json_err(
            result.get("error", "Erasure muvaffaqiyatsiz"),
            404 if "not found" in str(result.get("error", "")).lower() else 500
        )

    @app.put("/api/students/<int:sid>/attendance")
    @_require_json_fields("status")
    def api_set_attendance(sid: int):
        b = request.get_json()
        ok = repo.set_attendance(sid, b["status"], b.get("day"))
        return _json_ok() if ok else _json_err("Noto'g'ri status", 400)

    @app.get("/api/classrooms/<int:cid>/attendance/live")
    def api_attendance_live(cid: int):
        """
        Jonli davomat snapshot (polling) — sahifani yangilamasdan
        keldi-ketdi. Yuz tanilganda agent school.db'ga yozadi, bu endpoint
        o'sha o'zgargan holatni qaytaradi (har 3s front-end so'raydi).
        """
        if repo.get_classroom(cid) is None:
            return _json_err("Sinfxona topilmadi", 404)
        # Sana validatsiyasi (classroom_detail bilan bir xil) — default bugun
        sel = (request.args.get("date") or "").strip()
        try:
            sel = datetime.strptime(sel, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            sel = date.today().isoformat()
        return _json_ok(repo.get_attendance_live(cid, sel))

    @app.post("/api/students/<int:sid>/photo")
    def api_upload_photo(sid: int):
        """O'quvchi rasmini yuklash (va imkon bo'lsa vektor yaratish)."""
        student = repo.get_student(sid)
        if student is None:
            return _json_err("O'quvchi topilmadi", 404)

        file = request.files.get("photo")
        if file is None or not file.filename:
            return _json_err("Rasm fayli yuborilmadi")

        ext = Path(file.filename).suffix.lower()
        if ext not in _ALLOWED_PHOTO:
            return _json_err("Faqat JPG/PNG/BMP qabul qilinadi")

        # Hajm tekshirish
        file.seek(0, 2)
        size = file.tell()
        file.seek(0)
        if size > _MAX_PHOTO_BYTES:
            return _json_err("Rasm hajmi 8 MB dan oshmasligi kerak")

        # Xavfsiz path — symlink/traversal himoyasi
        photo_path = _safe_photo_path(f"{sid}.jpg")
        if photo_path is None:
            return _json_err("Noto'g'ri fayl yo'li", 400)

        # Shifrlangan saqlash (transparent)
        plaintext = file.read()
        if not get_photo_storage().save(photo_path, plaintext):
            return _json_err("Rasm saqlanmadi", 500)

        # Vektor yaratishga urinish (modellar bo'lsa)
        has_vector = _try_generate_vector(photo_path, student.student_code)
        repo.set_student_flags(sid, has_photo=True, has_vector=has_vector)

        logger.info("O'quvchi rasmi yuklandi: %s", student.student_code)
        audit(Events.STUDENT_PHOTO_UPLOAD, actor=_audit_actor(),
              student_id=sid, student_code=student.student_code,
              has_vector=str(has_vector))
        return _json_ok({"has_vector": has_vector})

    @app.get("/api/students/<int:sid>/photo")
    def api_get_photo(sid: int):
        """O'quvchi rasmini ko'rsatish (transparent decrypt)."""
        photo_path = _safe_photo_path(f"{sid}.jpg")
        if photo_path is None or not photo_path.exists():
            abort(404)
        data = get_photo_storage().read(photo_path)
        if data is None:
            abort(404)
        return Response(data, mimetype="image/jpeg")

    # =================================================
    # REST API - O'qituvchi (maktab darajasida)
    # =================================================

    @app.get("/api/teachers")
    def api_list_teachers():
        return _json_ok([t.to_dict() for t in repo.list_teachers()])

    @app.post("/api/teachers")
    @_require_json_fields("full_name")
    def api_add_teacher():
        b = request.get_json()
        tid = repo.add_teacher(
            b["full_name"],
            subject=b.get("subject", ""),
            phone=b.get("phone", ""),
            mahalla=b.get("mahalla", ""),
            gender=b.get("gender", ""),
            birth_date=b.get("birth_date", ""),
        )
        if tid < 0:
            return _json_err("O'qituvchi qo'shilmadi", 500)
        logger.info("O'qituvchi qo'shildi: %s (id=%d)", b["full_name"], tid)
        audit(Events.TEACHER_CREATE, actor=_audit_actor(),
              teacher_id=tid, full_name=b["full_name"])
        return _json_ok({"id": tid})

    @app.put("/api/teachers/<int:tid>")
    @_require_json_fields("full_name")
    def api_update_teacher(tid: int):
        b = request.get_json()
        ok = repo.update_teacher(
            tid, b["full_name"],
            subject=b.get("subject", ""),
            phone=b.get("phone", ""),
            mahalla=b.get("mahalla", ""),
            gender=b.get("gender", ""),
            birth_date=b.get("birth_date", ""),
        )
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.delete("/api/teachers/<int:tid>")
    def api_delete_teacher(tid: int):
        ok = repo.delete_teacher(tid)
        if ok:
            audit(Events.TEACHER_DELETE, actor=_audit_actor(), teacher_id=tid)
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.post("/api/teachers/<int:tid>/photo")
    def api_upload_teacher_photo(tid: int):
        """O'qituvchi rasmini yuklash (+ imkon bo'lsa vektor)."""
        teacher = repo.get_teacher(tid)
        if teacher is None:
            return _json_err("O'qituvchi topilmadi", 404)

        file = request.files.get("photo")
        if file is None or not file.filename:
            return _json_err("Rasm fayli yuborilmadi")

        ext = Path(file.filename).suffix.lower()
        if ext not in _ALLOWED_PHOTO:
            return _json_err("Faqat JPG/PNG/BMP qabul qilinadi")

        file.seek(0, 2)
        size = file.tell()
        file.seek(0)
        if size > _MAX_PHOTO_BYTES:
            return _json_err("Rasm hajmi 8 MB dan oshmasligi kerak")

        photo_path = _safe_photo_path(f"t{tid}.jpg")
        if photo_path is None:
            return _json_err("Noto'g'ri fayl yo'li", 400)
        plaintext = file.read()
        if not get_photo_storage().save(photo_path, plaintext):
            return _json_err("Rasm saqlanmadi", 500)

        has_vector = _try_generate_vector(photo_path, f"TCH-{tid:04d}")
        repo.set_teacher_flags(tid, has_photo=True, has_vector=has_vector)
        logger.info(f"O'qituvchi rasmi yuklandi: {teacher.full_name}")
        return _json_ok({"has_vector": has_vector})

    @app.get("/api/teachers/<int:tid>/photo")
    def api_get_teacher_photo(tid: int):
        """O'qituvchi rasmini ko'rsatish (transparent decrypt)."""
        photo_path = _safe_photo_path(f"t{tid}.jpg")
        if photo_path is None or not photo_path.exists():
            abort(404)
        data = get_photo_storage().read(photo_path)
        if data is None:
            abort(404)
        return Response(data, mimetype="image/jpeg")

    # =================================================
    # Metrika va monitoring (Sessiya 5)
    # =================================================

    @app.get("/api/metrics")
    def api_metrics():
        """JSON metrika — observability uchun."""
        return jsonify(get_metrics().get_all())

    # =================================================
    # CONSENT MANAGEMENT (S2.W6 — GDPR-like compliance)
    # =================================================

    @app.get("/api/consents")
    def api_list_consents():
        """Barcha aktiv roziliklar ro'yxati."""
        return _json_ok(consent_mgr.list_consents())

    @app.post("/api/consents")
    @_require_json_fields("scope", "scope_id", "consent_type", "holder")
    def api_grant_consent():
        """
        Rozilik berish.

        Body: {scope, scope_id, consent_type, holder, expires_at?}
        """
        b = request.get_json()
        ok = consent_mgr.grant_consent(
            scope=b["scope"],
            scope_id=b["scope_id"],
            consent_type=b["consent_type"],
            holder=b["holder"],
            expires_at=b.get("expires_at"),
        )
        if ok:
            audit("CONSENT_GRANT", actor=_audit_actor(),
                  scope=b["scope"], scope_id=b["scope_id"],
                  consent_type=b["consent_type"], holder=b["holder"])
            return _json_ok()
        return _json_err("Rozilik saqlanmadi", 500)

    @app.delete("/api/consents/<scope>/<scope_id>/<consent_type>")
    def api_revoke_consent(scope: str, scope_id: str, consent_type: str):
        """Rozilikni bekor qilish."""
        ok = consent_mgr.revoke_consent(scope, scope_id, consent_type)
        if ok:
            audit("CONSENT_REVOKE", actor=_audit_actor(),
                  scope=scope, scope_id=scope_id, consent_type=consent_type)
            return _json_ok()
        return _json_err("Topilmadi", 404)

    @app.get("/api/consents/<scope>/<scope_id>/<consent_type>/active")
    def api_check_consent(scope: str, scope_id: str, consent_type: str):
        """Rozilik aktiv ekanligini tekshirish."""
        return _json_ok({
            "active": consent_mgr.is_consent_active(scope, scope_id, consent_type)
        })

    # =================================================
    # BACKUP / RESTORE (S2.W7 — disaster recovery)
    # =================================================

    @app.post("/api/admin/backup")
    def api_create_backup():
        """Backup ZIP yaratish va URL qaytarish (download)."""
        from datetime import datetime, UTC
        body = request.get_json(silent=True) or {}
        school_code = (
            body.get("school_code")
            or repo.get_settings().get("school_code", "UNKNOWN")
        )
        include_queue = bool(body.get("include_queue", False))
        ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        backup_dir = Path(db_path).parent / "backups"
        backup_path = backup_dir / f"backup_{school_code}_{ts}.zip"
        result = backup_mgr.create_backup(
            backup_path, school_code, include_queue=include_queue
        )
        if result.get("success"):
            audit("BACKUP_CREATE", actor=_audit_actor(),
                  file=str(backup_path.name),
                  files=result.get("file_count", 0),
                  size_mb=round(result.get("total_bytes", 0) / 1024 / 1024, 1))
            return _json_ok({
                "file": str(backup_path.name),
                "path": str(backup_path),
                "sha256": result.get("sha256"),
                "file_count": result.get("file_count"),
                "total_bytes": result.get("total_bytes"),
            })
        return _json_err(result.get("error", "Backup xatosi"), 500)

    # =================================================
    # KEY ROTATION (S2.W8 — security)
    # =================================================

    @app.post("/api/admin/reload-config")
    def api_reload_config():
        """
        S2.W10 — Config hot-reload trigger (HTTP).

        Sozlamalar UI'dan config.json o'zgartirilgandan keyin
        agent'ga restart qilmasdan yangilashni xabar berish.
        """
        from config.config_manager import ConfigManager
        try:
            cfg = ConfigManager.get_instance()
            ok = cfg.reload()
            if ok:
                audit("CONFIG_RELOAD", actor=_audit_actor())
                return _json_ok({"message": "Config qayta yuklandi"})
            return _json_err("Config yuklab bo'lmadi", 500)
        except Exception as e:
            return _json_err(f"Reload xatosi: {e}", 500)

    @app.post("/api/admin/migrate-pii")
    def api_migrate_pii():
        """
        B2 — Eski plaintext PII'ni encrypted holatga migrate qilish.

        Query: ?dry_run=1 — faqat hisob (UPDATE yo'q)
        """
        dry_run = request.args.get("dry_run", "").lower() in ("1", "true")
        try:
            # Lazy import (heavy)
            sys.path.insert(0, str(Path(__file__).parent.parent))
            from scripts.migrate_pii import migrate_pii
            stats = migrate_pii(db_path, dry_run=dry_run)
            audit("PII_MIGRATION", actor=_audit_actor(),
                  dry_run=str(dry_run),
                  students=stats["students_migrated"],
                  teachers=stats["teachers_migrated"],
                  errors=len(stats["errors"]))
            return _json_ok(stats)
        except Exception as e:
            return _json_err(f"Migration xatosi: {e}", 500)

    @app.post("/api/admin/rotate-key")
    def api_rotate_key():
        """
        Kalit rotatsiya — yangi DPAPI kalit yaratish, eski kalit
        keyring'ga ko'chiriladi (MultiFernet decrypt'ni davom ettiradi).
        """
        from utils.crypto import CryptoManager
        crypto = CryptoManager()
        ok = crypto.rotate_key()
        if ok:
            audit("KEY_ROTATE", actor=_audit_actor())
            logger.info("Admin parol orqali kalit rotatsiya qilindi")
            return _json_ok({"message": "Kalit muvaffaqiyatli rotatsiya qilindi"})
        return _json_err("Kalit rotatsiya muvaffaqiyatsiz", 500)

    @app.get("/api/admin/backups")
    def api_list_backups():
        """Mavjud backup fayllar ro'yxati."""
        backup_dir = Path(db_path).parent / "backups"
        if not backup_dir.exists():
            return _json_ok([])
        items = []
        for f in sorted(backup_dir.glob("backup_*.zip"), reverse=True):
            stat = f.stat()
            items.append({
                "file": f.name,
                "size_bytes": stat.st_size,
                "created_at": stat.st_mtime,
            })
        return _json_ok(items)

    @app.post("/api/admin/restore")
    def api_restore_backup():
        """
        A2 — Backup'dan tiklash (UI/CLI orqali).

        Body:
            {"file": "backup_XOR-042_20260528_123000.zip",
             "verify_hash": "abc123..."} (ixtiyoriy)

        Mavjud fayllar `<name>.pre_restore_<ts>` qilib saqlanadi
        (rollback mumkin).
        """
        body = request.get_json(silent=True) or {}
        filename = body.get("file", "").strip()
        if not filename:
            return _json_err("`file` maydoni majburiy", 400)

        # Path traversal himoyasi
        if "/" in filename or "\\" in filename or ".." in filename:
            return _json_err("Noto'g'ri fayl nomi", 400)

        backup_dir = Path(db_path).parent / "backups"
        backup_path = backup_dir / filename
        if not backup_path.exists():
            return _json_err(f"Backup fayli topilmadi: {filename}", 404)

        verify_hash = body.get("verify_hash")
        result = backup_mgr.restore_backup(
            backup_path,
            verify_hash=verify_hash,
            keep_existing=True,
        )
        if result.get("success"):
            audit(
                "BACKUP_RESTORE",
                actor=_audit_actor(),
                file=filename,
                restored_files=len(result.get("restored_files", [])),
                backed_up_existing=len(result.get("backed_up_existing", [])),
            )
            return _json_ok({
                "restored_files": result.get("restored_files", []),
                "backed_up_existing_count": len(result.get("backed_up_existing", [])),
                "meta": result.get("meta", {}),
                "warning": "Agent restart kerak — yangi data effective bo'lishi uchun",
            })
        return _json_err(result.get("error", "Restore xatosi"), 500)

    @app.get("/api/admin/diagnostics")
    def api_diagnostics():
        """
        Operator diagnostika endpoint (D.C22).

        Sysadmin uchun: agent holati, kameralar, queue, async tasklar,
        watchdog, oxirgi xato vaqti. RDP/SSH kerak emas — bitta GET.
        """
        import os
        import sys
        import time as _t
        try:
            metrics_all = get_metrics().get_all()
            return jsonify({
                "agent": {
                    "uptime_seconds": metrics_all.get("uptime_seconds"),
                    "pid": os.getpid(),
                    "python_version": sys.version.split()[0],
                    "platform": sys.platform,
                    "log_dir": str(Path(__file__).parent.parent / "logs"),
                    "version": AGENT_VERSION,
                },
                "system": metrics_all.get("system", {}),
                "cameras": metrics_all.get("frame_bus", {}),
                "queue": metrics_all.get("queue", {}),
                "async_tasks": metrics_all.get("agent", {}),
                "watchdog": metrics_all.get("watchdog", {}),
                "supervisor": metrics_all.get("supervisor", {}),
                "timestamp": _t.time(),
            })
        except Exception as e:
            return _json_err(f"Diagnostika xatosi: {e}", 500)

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith("/api/"):
            return _json_err("Topilmadi", 404)
        return redirect(url_for("index"))

    return app
