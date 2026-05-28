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

from pathlib import Path
from functools import wraps
from typing import Optional

import time
from datetime import datetime, date

from flask import (
    Flask, render_template, request, jsonify, redirect, url_for,
    abort, Response, send_file
)

from school.school_repository import SchoolRepository, WEEKDAYS
from utils.logger import get_logger
from web.security import install_security
from web.photo_storage import get_photo_storage
from core.metrics import get_metrics
from core.frame_bus import get_frame_bus

logger = get_logger(__name__)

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
    bus = get_frame_bus()
    if bus.get_latest(rtsp) is not None:
        logger.debug(f"MJPEG: frame_bus rejimi ({rtsp[:30]}...)")
        try:
            for frame in bus.subscribe(rtsp, max_duration=_STREAM_MAX_SECONDS):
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
            logger.debug(f"frame_bus MJPEG tugadi: {e}")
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
        from recognition.offline_sface import OfflineSFace
        from recognition.local_db import LocalDatabase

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

    def _safe_photo_path(filename: str) -> Optional[Path]:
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
        b = request.get_json()
        ok = repo.save_settings(b)
        if not ok:
            return _json_err("Sozlamalar saqlanmadi", 500)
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
        logger.info(f"Sinfxona qo'shildi: {b['name']} (id={cid})")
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
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.delete("/api/students/<int:sid>")
    def api_delete_student(sid: int):
        ok = repo.delete_student(sid)
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.put("/api/students/<int:sid>/attendance")
    @_require_json_fields("status")
    def api_set_attendance(sid: int):
        b = request.get_json()
        ok = repo.set_attendance(sid, b["status"], b.get("day"))
        return _json_ok() if ok else _json_err("Noto'g'ri status", 400)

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

        logger.info(f"O'quvchi rasmi yuklandi: {student.student_code}")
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
        logger.info(f"O'qituvchi qo'shildi: {b['full_name']} (id={tid})")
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

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith("/api/"):
            return _json_err("Topilmadi", 404)
        return redirect(url_for("index"))

    return app
