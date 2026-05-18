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

import time
from datetime import datetime, date

from flask import (
    Flask, render_template, request, jsonify, redirect, url_for,
    abort, Response, send_file
)

from school.school_repository import SchoolRepository, WEEKDAYS
from utils.logger import get_logger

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

    OpenCV orqali kadrlarni o'qiydi va brauzerga <img> uchun
    multipart/x-mixed-replace formatda yuboradi. Resurs himoyasi:
    FPS cheklash va maksimal davomiylik.

    Args:
        rtsp: RTSP URL

    Yields:
        bytes: multipart JPEG kadr bo'laklari
    """
    import sys
    import cv2  # lazy import - testlar uchun og'ir bo'lmasin

    src = str(rtsp).strip()
    if src.isdigit():
        # USB/web-kamera (indeks). FFMPEG bilan ochilmaydi.
        idx = int(src)
        if sys.platform == "win32":
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap = cv2.VideoCapture(idx)
        else:
            cap = cv2.VideoCapture(idx)
    else:
        cap = cv2.VideoCapture(src, cv2.CAP_FFMPEG)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    try:
        if not cap.isOpened():
            logger.warning(f"Jonli ko'rinish: kamera ochilmadi ({rtsp[:30]}...)")
            return

        start = time.time()
        frame_interval = 1.0 / _STREAM_FPS
        encode_params = [cv2.IMWRITE_JPEG_QUALITY, _STREAM_JPEG_QUALITY]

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

        import cv2
        from detection.face_detector import FaceDetector
        from recognition.offline_sface import OfflineSFace
        from recognition.local_db import LocalDatabase

        img = cv2.imread(str(image_path))
        if img is None:
            return False

        detector = FaceDetector(str(yunet))
        faces = detector.detect(img)
        if not faces:
            return False

        # Eng katta yuz + alignCrop (runtime bilan AYNAN bir xil yo'l -
        # aks holda enrollment vs webcam embedding'lari mos kelmaydi)
        f = max(faces, key=lambda fc: fc.bbox[2] * fc.bbox[3])
        sf = OfflineSFace(str(sface))
        embedding = sf.embed_face(img, f.bbox, f.landmarks, f.confidence)

        db = LocalDatabase(str(_DATA_DIR / "local_vectors.db"))
        ok = db.upsert(person_id, embedding)
        db.close()
        return ok

    except Exception as e:  # noqa: BLE001
        logger.debug(f"Vektor yaratilmadi: {e}")
        return False


def create_app(db_path: str = _DEFAULT_DB) -> Flask:
    """
    Flask ilovasini yaratish (app factory).

    Args:
        db_path: SchoolRepository SQLite fayli yo'li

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
    photo_dir = Path(db_path).parent / "photos"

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

        # Kameralar SINF emas, sinfning uy XONASIga bog'langan
        cameras = (repo.list_cameras(room.home_room_id)
                   if room.home_room_id else [])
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
            rooms=[r.to_dict() for r in repo.list_rooms()],
        )

    @app.route("/rooms")
    def rooms_page():
        """Fizik xonalar boshqaruvi (sinf'dan alohida)."""
        rooms = repo.list_rooms()
        cams_by_room = {r.id: repo.list_cameras(r.id) for r in rooms}
        return render_template(
            "rooms.html",
            rooms=rooms,
            cams_by_room=cams_by_room,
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
            b.get("teacher_id"), b.get("room_id"),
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
            b.get("teacher_id"), b.get("room_id"),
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
        # Kamera SINF emas, XONAGA bog'lanadi - sinfning uy xonasiga
        room = repo.get_classroom(cid)
        if room is None:
            return _json_err("Sinf topilmadi", 404)
        if not room.home_room_id:
            return _json_err("Sinfning uy xonasi yo'q", 400)
        b = request.get_json()
        camera_id = repo.add_camera(room.home_room_id, b["name"], b["rtsp"])
        if camera_id < 0:
            return _json_err("Kamera qo'shilmadi", 500)
        return _json_ok({"id": camera_id})

    @app.post("/api/rooms/<int:rid>/cameras")
    @_require_json_fields("name", "rtsp")
    def api_add_room_camera(rid: int):
        """Maxsus xonaga (Informatika/sport) kamera qo'shish."""
        if repo.get_room(rid) is None:
            return _json_err("Xona topilmadi", 404)
        b = request.get_json()
        camera_id = repo.add_camera(rid, b["name"], b["rtsp"])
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
    # REST API - Xona (rooms) - SINF dan ALOHIDA
    # =================================================

    @app.get("/api/rooms")
    def api_list_rooms():
        return _json_ok([r.to_dict() for r in repo.list_rooms()])

    @app.post("/api/rooms")
    @_require_json_fields("name")
    def api_add_room():
        b = request.get_json()
        rid = repo.add_room(
            b["name"], b.get("building", ""), int(b.get("floor", 1))
        )
        if rid < 0:
            return _json_err("Xona qo'shilmadi", 500)
        logger.info(f"Xona qo'shildi: {b['name']} (id={rid})")
        return _json_ok({"id": rid})

    @app.put("/api/rooms/<int:rid>")
    @_require_json_fields("name")
    def api_update_room(rid: int):
        b = request.get_json()
        ok = repo.update_room(
            rid, b["name"], b.get("building", ""), int(b.get("floor", 1))
        )
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.delete("/api/rooms/<int:rid>")
    def api_delete_room(rid: int):
        ok = repo.delete_room(rid)
        if not ok:
            return _json_err(
                "O'chirilmadi: xonaga sinf/dars/kamera bog'langan", 409
            )
        return _json_ok()

    # =================================================
    # REST API + sahifa - Bayram / dam olish kunlari
    # =================================================

    @app.route("/holidays")
    def holidays_page():
        """Bayram/dam kunlari boshqaruvi (bu kunlar agent ishlamaydi)."""
        return render_template(
            "holidays.html",
            holidays=[h.to_dict() for h in repo.list_holidays()],
            today=date.today().isoformat(),
        )

    @app.get("/api/holidays")
    def api_list_holidays():
        return _json_ok([h.to_dict() for h in repo.list_holidays()])

    @app.post("/api/holidays")
    @_require_json_fields("start_date")
    def api_add_holiday():
        b = request.get_json()
        hid = repo.add_holiday(
            b["start_date"], b.get("end_date", ""), b.get("name", "")
        )
        if hid < 0:
            return _json_err("Qo'shilmadi (sana noto'g'ri?)", 400)
        logger.info(f"Bayram qo'shildi: {b.get('name', '')} (id={hid})")
        return _json_ok({"id": hid})

    @app.delete("/api/holidays/<int:hid>")
    def api_delete_holiday(hid: int):
        ok = repo.delete_holiday(hid)
        return _json_ok() if ok else _json_err("Topilmadi", 404)

    @app.get("/api/holidays/check")
    def api_holiday_check():
        """Berilgan kun (?date=) bayrammi (default - bugun)."""
        d = (request.args.get("date") or "").strip() or None
        return _json_ok({"holiday": repo.is_holiday(d)})

    # =================================================
    # REST API - Davomat (real-vaqt polling uchun)
    # =================================================

    @app.get("/api/classrooms/<int:cid>/attendance")
    def api_classroom_attendance(cid: int):
        """
        Sinf davomati snapshot'i (sahifa real-vaqt yangilanishi uchun).

        Kamera avtomatik belgilagach foydalanuvchi sahifani qayta
        yuklamasdan ko'rsin - JS shu endpointni davriy so'raydi.
        """
        if repo.get_classroom(cid) is None:
            return _json_err("Sinf topilmadi", 404)
        sel = (request.args.get("date") or "").strip()
        try:
            sel = datetime.strptime(sel, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            sel = date.today().isoformat()
        students = repo.list_students(cid, sel)
        return _json_ok({
            "date": sel,
            "summary": repo.get_attendance_summary(cid, sel),
            "students": [
                {"id": s.id, "attendance": s.attendance} for s in students
            ],
        })

    # =================================================
    # JONLI KUZATUV - davomat agenti holati
    # =================================================

    # ABSOLYUT yo'l: send_file nisbiy yo'lni Flask root_path (web/) ga
    # nisbatan hal qiladi -> noto'g'ri. resolve() bilan absolyut.
    _data_dir = Path(db_path).resolve().parent
    _status_file = _data_dir / "agent_status.json"

    @app.get("/api/agent/status")
    def api_agent_status():
        """
        Davomat agenti jonli holati (alohida jarayon -> fayl orqali).

        agent_status.json ni o'qiydi. updated_at 15s dan eski yoki
        fayl yo'q -> agent ishlamayapti deb hisoblanadi.
        """
        import json as _json
        import time as _time
        if not _status_file.exists():
            return _json_ok({"alive": False, "reason": "status fayl yo'q"})
        try:
            raw = _status_file.read_text(encoding="utf-8")
            data = _json.loads(raw)
        except (OSError, ValueError) as e:
            return _json_ok({"alive": False, "reason": f"o'qilmadi: {e}"})

        upd = data.get("updated_at")
        age = None
        alive = False
        if upd:
            try:
                ts = datetime.fromisoformat(upd).timestamp()
                age = max(0.0, _time.time() - ts)
                alive = age <= 15.0
            except ValueError:
                pass
        data["alive"] = alive
        data["age_sec"] = round(age, 1) if age is not None else None
        return _json_ok(data)

    _preview_dir = _data_dir / "preview"

    @app.get("/api/agent/preview/<int:rid>")
    def api_agent_preview(rid: int):
        """
        Agent ko'rgan oxirgi kadr (yuz ramkalari bilan).

        Bitta USB webcam'ni faqat agent ochadi - shuning uchun web
        ikkinchi marta ocholmaydi. Agent JPEG snapshot yozadi, biz
        shuni beramiz (RTSP'da ham, webcam'da ham, konfliktsiz).
        """
        p = _preview_dir / f"room_{rid}.jpg"
        if not p.exists():
            abort(404)
        resp = send_file(str(p), mimetype="image/jpeg")
        resp.headers["Cache-Control"] = "no-store, max-age=0"
        return resp

    @app.route("/monitoring")
    def monitoring_page():
        """Jonli kuzatuv sahifasi (agent + kamera + tanish holati)."""
        return render_template("monitoring.html")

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

        photo_dir.mkdir(parents=True, exist_ok=True)
        photo_path = photo_dir / f"{sid}.jpg"
        file.save(str(photo_path))

        # Vektor yaratishga urinish (modellar bo'lsa)
        has_vector = _try_generate_vector(photo_path, student.student_code)
        repo.set_student_flags(sid, has_photo=True, has_vector=has_vector)

        logger.info(f"O'quvchi rasmi yuklandi: {student.student_code}")
        return _json_ok({"has_vector": has_vector})

    @app.get("/api/students/<int:sid>/photo")
    def api_get_photo(sid: int):
        """O'quvchi rasmini ko'rsatish."""
        photo_path = photo_dir / f"{sid}.jpg"
        if not photo_path.exists():
            abort(404)
        return send_file(str(photo_path), mimetype="image/jpeg")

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

        photo_dir.mkdir(parents=True, exist_ok=True)
        photo_path = photo_dir / f"t{tid}.jpg"
        file.save(str(photo_path))

        has_vector = _try_generate_vector(photo_path, f"TCH-{tid:04d}")
        repo.set_teacher_flags(tid, has_photo=True, has_vector=has_vector)
        logger.info(f"O'qituvchi rasmi yuklandi: {teacher.full_name}")
        return _json_ok({"has_vector": has_vector})

    @app.get("/api/teachers/<int:tid>/photo")
    def api_get_teacher_photo(tid: int):
        """O'qituvchi rasmini ko'rsatish."""
        photo_path = photo_dir / f"t{tid}.jpg"
        if not photo_path.exists():
            abort(404)
        return send_file(str(photo_path), mimetype="image/jpeg")

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith("/api/"):
            return _json_err("Topilmadi", 404)
        return redirect(url_for("index"))

    return app
