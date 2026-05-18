"""
AttendanceRunner - jonli kamera oqimini davomat engine ga ulaydi.

Har kamera (school.db dan, XONAGA - cam.room_id - bog'langan)
uchun alohida ishchi thread:

    jadval darvozasi -> kamera faqat dars vaqtida ulanadi
        -> kadr -> sampler (FPS) -> YuNet detect
        -> IoU tracker (track-then-recognize)
        -> sifat + yorug'lik darvozasi
        -> SFace embedding -> engine.observe (konsensus -> set_attendance)

Mavjud modullar QAYTA ishlatiladi (CameraConnector, FrameSampler,
FaceDetector, QualityFilter, OfflineSFace). Bu modul jonli yo'l -
og'ir bog'liqliklar (cv2/model/RTSP) tufayli unit-test emas;
mantiq engine/gallery/tracker da test qilinadi.

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import os
import json
import time
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List

import cv2
import numpy as np

from config.config_manager import CameraConfig
from camera.connector import CameraConnector
from camera.frame_sampler import FrameSampler
from detection.face_detector import FaceDetector, DEFAULT_YUNET_MODEL
from detection.quality_filter import QualityFilter
from config.config_manager import QualityConfig
from recognition.offline_sface import OfflineSFace, DEFAULT_SFACE_MODEL
from school.school_repository import SchoolRepository
from recognition.local_db import LocalDatabase
from attendance.tracker import IoUTracker
from attendance.attendance_engine import AttendanceEngine, AttendanceConfig
from utils.resource import resource_path
from utils.logger import get_logger

# Yorug'lik darvozasi endi AttendanceConfig.min/max_brightness dan
# (sozlanadi). Sobit 40-220 webcam/sharoitda juda tor edi va yuzni
# JIM tashlab yuborardi - endi log + sozlanadigan.

# Iz HAL bo'lsa (tanildi) qayta tanish qilinmaydi. Tanilmagan iz
# esa dars davomida uzluksiz urinaveradi (avval 8 marta urinib
# butunlay tashlab qo'yardi - bu jiddiy nuqson edi: o'quvchi keyin
# kameraga qarasa ham belgilanmasdi). CPU jadval darvozasi + past
# FPS + kichik sinf galereyasi bilan baribir chegaralangan.

# Dars yo'q bo'lganda kamera tekshiruvini sekinlatish (sek)
IDLE_SLEEP_SEC = 15.0

# Jonli preview: kadrni shu davrda bir marta yozadi (disk/CPU tejash)
PREVIEW_INTERVAL = 0.6
PREVIEW_WIDTH = 480
PREVIEW_JPEG_Q = 60


class AttendanceRunner:
    """
    Barcha sinf kameralari uchun davomat ishchilarini boshqaradi.

    Args:
        school_db: school.db yo'li (sinf/kamera/jadval/davomat)
        vectors_db: local_vectors.db yo'li (SFace galereya)
        config: AttendanceConfig (None -> default)
    """

    def __init__(
        self,
        school_db: str,
        vectors_db: str = "data/local_vectors.db",
        config: Optional[AttendanceConfig] = None,
    ):
        self.logger = get_logger(__name__)
        self.repo = SchoolRepository(school_db)
        self.local_db = LocalDatabase(vectors_db)
        self.config = config or AttendanceConfig()
        self.engine = AttendanceEngine(self.repo, self.local_db, self.config)

        # Modellar - bitta umumiy nusxa (RAM tejash: SFace 37MB x1)
        self.detector = FaceDetector(resource_path(DEFAULT_YUNET_MODEL))
        self.recognizer = OfflineSFace(resource_path(DEFAULT_SFACE_MODEL))
        # Sifat darvozasi AttendanceConfig'dan (deploy bo'yicha
        # sozlanadi). max_blur kanonik 112x112 da kalibrlangan.
        self.quality = QualityFilter(QualityConfig(
            min_face_px=self.config.min_face_px,
            max_blur=self.config.max_blur,
            max_yaw_deg=self.config.max_yaw_deg,
        ))
        self._min_bright = self.config.min_brightness
        self._max_bright = self.config.max_brightness

        # cv2 FaceDetectorYN/FaceRecognizerSF bitta nusxa, lekin har
        # kamera alohida thread. OpenCV bu obyektlar thread-safe
        # ekanini KAFOLATLAMAYDI (detect setInputSize ni mutatsiya
        # qiladi) -> inference serializatsiya qilinadi. Davomat past
        # FPS + jadval darvozasi tufayli bu cheklov sezilmaydi.
        self._infer_lock = threading.Lock()

        self._threads: List[threading.Thread] = []
        self._running = False

        # JONLI KUZATUV: agent o'z holatini data/agent_status.json ga
        # davriy yozadi; web UI shuni o'qib real-vaqt ko'rsatadi
        # (agent va web alohida jarayon - fayl orqali bog'lanish).
        self._status_path = Path(school_db).parent / "agent_status.json"
        # JONLI PREVIEW: agent kamera egasi (bitta USB webcam'ni faqat
        # bitta jarayon ochadi) -> o'zi ko'rgan kadrni yuz ramkalari
        # bilan JPEG qilib yozadi; web UI shuni ko'rsatadi (ikkinchi
        # kamera ochilmaydi, konfliktsiz; RTSP'da ham ishlaydi).
        self._preview_dir = Path(school_db).parent / "preview"
        try:
            self._preview_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self._preview_ts: dict = {}
        self._status_lock = threading.Lock()
        self._status = {
            "pid": os.getpid(),
            "started_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": None,
            "rooms": {},
        }

    # ----------------------------------------------------------------

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _status_set(self, room_id: int, **kw) -> None:
        """Xona holatini yangilash (thread-safe)."""
        with self._status_lock:
            r = self._status["rooms"].setdefault(str(room_id), {})
            r.update(kw)
            self._status["updated_at"] = self._now()

    def _write_preview(self, room_id: int, frame, faces=None,
                       label: str = "") -> None:
        """
        Agent ko'rgan kadrni yuz ramkalari bilan JPEG ga yozadi
        (throttle: PREVIEW_INTERVAL). Web UI shuni jonli ko'rsatadi.
        Ikkinchi kamera ochilmaydi - agent yagona iste'molchi.
        """
        now = time.time()
        if now - self._preview_ts.get(room_id, 0.0) < PREVIEW_INTERVAL:
            return
        self._preview_ts[room_id] = now
        try:
            img = frame.copy()
            for f in (faces or []):
                x, y, w, h = (int(v) for v in f.bbox)
                cv2.rectangle(img, (x, y), (x + w, y + h), (0, 200, 0), 2)
            if label:
                cv2.putText(img, label, (8, 26),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                            (0, 220, 0), 2, cv2.LINE_AA)
            hgt, wid = img.shape[:2]
            if wid > PREVIEW_WIDTH:
                nh = int(hgt * PREVIEW_WIDTH / wid)
                img = cv2.resize(img, (PREVIEW_WIDTH, nh))
            ok, buf = cv2.imencode(
                ".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, PREVIEW_JPEG_Q]
            )
            if not ok:
                return
            dst = self._preview_dir / f"room_{room_id}.jpg"
            tmp = str(dst) + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(buf.tobytes())
            os.replace(tmp, dst)
        except (OSError, cv2.error) as e:
            self.logger.debug(f"preview yozilmadi: {e}")

    def _status_writer(self) -> None:
        """Holatni har 2s da JSON ga atomik yozadi (heartbeat)."""
        while self._running:
            try:
                with self._status_lock:
                    self._status["updated_at"] = self._now()
                    data = json.dumps(self._status, ensure_ascii=False)
                tmp = str(self._status_path) + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(data)
                os.replace(tmp, self._status_path)
            except OSError as e:
                self.logger.debug(f"status yozilmadi: {e}")
            self._sleep(2.0)

    def start(self) -> None:
        """Har kamera uchun ishchi thread ishga tushirish."""
        if self._running:
            return
        cameras = self.repo.list_all_cameras()
        if not cameras:
            self.logger.warning("Davomat: school.db da kamera yo'q")
            return

        self._running = True
        for cam in cameras:
            t = threading.Thread(
                target=self._camera_worker,
                args=(cam,),
                name=f"Attend-cam{cam.id}",
                daemon=True,
            )
            t.start()
            self._threads.append(t)
        # Status yozuvchi thread (jonli kuzatuv)
        sw = threading.Thread(
            target=self._status_writer, name="Attend-status", daemon=True
        )
        sw.start()
        self._threads.append(sw)
        self.logger.info(
            f"Davomat runner ishga tushdi: {len(cameras)} kamera"
        )

    def stop(self) -> None:
        """Barcha ishchilarni to'xtatish."""
        self._running = False
        for t in self._threads:
            t.join(timeout=5.0)
        self._threads.clear()
        self.local_db.close()
        self.repo.close()
        self.logger.info("Davomat runner to'xtatildi")

    # ----------------------------------------------------------------

    def _camera_worker(self, cam) -> None:
        """Bitta kamera tsikli (jadval darvozasi bilan)."""
        # Kamera XONAGA bog'langan (cam.room_id). Engine xona-asosli:
        # shu xonada hozir qaysi guruh dars qilayotganini hal qiladi.
        room_id = cam.room_id
        sampler = FrameSampler()
        tracker = IoUTracker()
        connector: Optional[CameraConnector] = None
        self._status_set(room_id, camera_name=cam.name, state="kutilmoqda",
                         recording=False, faces=0, last_match=None)

        while self._running:
            # JADVAL DARVOZASI - dars yo'q bo'lsa kamera ulanmaydi
            if not self.engine.is_recording(room_id):
                if connector is not None:
                    connector.stop()
                    connector = None
                    tracker.reset()
                    self.logger.debug(
                        f"Xona {room_id}: dars yo'q, kamera uxlamoqda"
                    )
                self._status_set(room_id, state="dars yo'q (uxlamoqda)",
                                 recording=False)
                self._sleep(IDLE_SLEEP_SEC)
                continue

            # TO'LIQ (100%): sinfning hamma vektorli o'quvchisi kelgan ->
            # dars/period o'zgarguncha kamerani uzib CPU tejaymiz.
            if self.engine.is_class_complete(room_id):
                if connector is not None:
                    connector.stop()
                    connector = None
                    tracker.reset()
                    self.logger.info(
                        f"Xona {room_id}: 100% kelgan - kamera uzildi "
                        "(dars/period o'zgarguncha kuzatilmaydi)"
                    )
                self._status_set(
                    room_id, state="to'liq (100%) - kuzatuv to'xtatildi",
                    recording=False, faces=0,
                )
                self._sleep(IDLE_SLEEP_SEC)
                continue

            # Dars bor - kamera ulanishi
            if connector is None:
                connector = CameraConnector(
                    CameraConfig(id=str(cam.id), name=cam.name, rtsp=cam.rtsp)
                )
                connector.start()
                self.logger.info(
                    f"Xona {room_id}: dars boshlandi, kamera {cam.id} faol"
                )
                les = self.engine.current_lesson(room_id)
                self._status_set(
                    room_id, state="dars - kuzatilyapti", recording=True,
                    cohort_id=(les or {}).get("classroom_id"),
                    subject=(les or {}).get("subject", ""),
                )

            frame_data = connector.get_frame(timeout=1.0)
            if frame_data is None:
                continue
            if not sampler.should_process(frame_data.frame):
                # Tanish yo'q (harakatsiz) - feed uzilmasin: oddiy preview
                self._write_preview(room_id, frame_data.frame)
                continue

            try:
                self._process_frame(
                    room_id, frame_data.frame, tracker
                )
            except Exception as e:  # noqa: BLE001 - bitta kadr xatosi tsiklni o'ldirmasin
                self.logger.error(f"Kadr qayta ishlash xatosi: {e}")

        if connector is not None:
            connector.stop()

    def _process_frame(
        self,
        room_id: int,
        frame: np.ndarray,
        tracker: IoUTracker,
    ) -> None:
        """Bitta sample kadr: detect -> track -> quality -> SFace -> engine."""
        with self._infer_lock:
            faces = self.detector.detect(frame)
        if not faces:
            self._status_set(room_id, faces=0, last_frame=self._now())
            return
        self.logger.debug(f"Xona {room_id}: {len(faces)} yuz topildi")
        self._status_set(room_id, faces=len(faces), last_frame=self._now())
        # Yuz ramkalari + oxirgi tanish yorlig'i bilan jonli preview
        with self._status_lock:
            _lm = (self._status["rooms"].get(str(room_id)) or {}).get(
                "last_match")
        _lbl = (f"{_lm['code']} {_lm['cos']} {_lm['status']}"
                if _lm else "tekshirilmoqda...")
        self._write_preview(room_id, frame, faces, _lbl)

        bboxes = [f.bbox for f in faces]
        assigned = tracker.update(bboxes)

        for (track_id, _), face in zip(assigned, faces):
            track = tracker.get(track_id)

            # Track-then-recognize: faqat HAL bo'lgan (tanilgan) iz
            # o'tkazib yuboriladi. Tanilmagan iz uzluksiz urinaveradi.
            if track.resolved_code:
                continue

            # Sifat darvozasi
            qr = self.quality.check(frame, face)
            if not qr.passed:
                self.logger.debug(
                    f"Xona {room_id}: yuz sifat past ({qr.reason.value}, "
                    f"o'lcham={qr.face_size} blur={qr.blur_score:.0f})"
                )
                continue

            x, y, w, h = face.bbox
            roi = frame[max(0, y):y + h, max(0, x):x + w]
            if roi.size == 0:
                self.logger.debug(
                    f"Xona {room_id}: ROI bo'sh (bbox={face.bbox}) - o't"
                )
                continue

            # Yorug'lik darvozasi (sozlanadi)
            mean_lum = float(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY).mean())
            if not (self._min_bright <= mean_lum <= self._max_bright):
                self.logger.debug(
                    f"Xona {room_id}: yorug'lik darvozasi "
                    f"({mean_lum:.0f} not in "
                    f"[{self._min_bright},{self._max_bright}]) - o't"
                )
                continue

            track.recognize_attempts += 1
            try:
                with self._infer_lock:
                    # alignCrop (5 nuqta) - to'liq kadr beriladi
                    emb = self.recognizer.embed_face(
                        frame, face.bbox, face.landmarks, face.confidence
                    )
            except (ValueError, RuntimeError) as e:
                self.logger.debug(f"Embedding olinmadi: {e}")
                continue

            result = self.engine.observe(room_id, emb)
            if result is None:
                self.logger.debug(
                    f"Xona {room_id}: moslik yo'q (galereyaga o'xshamadi "
                    "yoki dars yo'q)"
                )
            else:
                self.logger.debug(
                    f"Xona {room_id}: {result.get('student_code')} "
                    f"status={result.get('status')} "
                    f"cos={result.get('cosine', 0):.3f} "
                    f"ovoz={result.get('votes', '-')}"
                )
            if result is not None:
                self._status_set(
                    room_id,
                    last_match={
                        "code": result.get("student_code"),
                        "cos": round(float(result.get("cosine", 0)), 3),
                        "status": result.get("status"),
                        "at": self._now(),
                    },
                    marked=self.engine.marked_today(room_id),
                )
            if result and result.get("status") in ("present", "already"):
                # Iz hal qilindi - bu yuzni boshqa tanimaymiz (CPU tejash)
                track.resolved_code = result["student_code"]

    def _sleep(self, seconds: float) -> None:
        """To'xtatishga sezgir kutish (qisqa bo'laklar)."""
        waited = 0.0
        while waited < seconds and self._running:
            time.sleep(0.5)
            waited += 0.5
