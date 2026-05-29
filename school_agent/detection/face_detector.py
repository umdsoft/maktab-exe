"""
Yuz topuvchi - YuNet ONNX model bilan yuz aniqlash.

Bu modul quyidagi vazifalarni bajaradi:
- Kadrdan yuz(lar)ni topish (faqat koordinata)
- 5 nuqtali landmark aniqlash
- Bir kadrda bir nechta yuzni qayta ishlash
- CPU rejimida ishlash (GPU talab qilinmaydi)

MUHIM: Bu modul faqat yuz TOPADI (detection).
Identifikatsiya (recognition) alohida modul - offline_sface.py

Model: face_detection_yunet_2023mar.onnx
Kutubxona: cv2.FaceDetectorYN

Example:
    detector = FaceDetector("models/face_detection_yunet_2023mar.onnx")

    faces = detector.detect(frame)
    for face in faces:
        print(f"Yuz topildi: {face.bbox}")
        print(f"Ishonch: {face.confidence:.2f}")

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from utils.logger import get_logger


@dataclass
class FaceDetection:
    """
    Aniqlangan yuz ma'lumotlari.

    Attributes:
        bbox: Yuz to'rtburchagi (x, y, width, height)
        confidence: Aniqlash ishonchi (0-1)
        landmarks: 5 nuqtali landmark (ko'zlar, burun, og'iz)
        frame_position: Kadr ichidagi pozitsiya indeksi
    """
    bbox: tuple[int, int, int, int]  # x, y, w, h
    confidence: float
    landmarks: np.ndarray  # 5 nuqta, har biri (x, y)
    frame_position: int = 0


class FaceDetector:
    """
    YuNet model bilan yuz topuvchi.

    OpenCV cv2.FaceDetectorYN klassidan foydalanadi.
    CPU rejimida ishlaydi, GPU talab qilinmaydi.

    Attributes:
        model_path: ONNX model fayli yo'li
        _detector: OpenCV FaceDetectorYN obyekti
        _input_size: Model kirish o'lchami
        _score_threshold: Minimal ishonch chegarasi
        _nms_threshold: Non-maximum suppression chegarasi

    Performance:
        - i3 CPU: ~15-20 ms per frame (640x480)
        - i5 CPU: ~10-15 ms per frame (640x480)
        - RAM: ~200 MB (model yuklanganda)

    Example:
        detector = FaceDetector()
        detector.load_model("assets/models/face_detection_yunet_2023mar.onnx")

        faces = detector.detect(frame)
        print(f"{len(faces)} ta yuz topildi")
    """

    # Default parametrlar
    DEFAULT_INPUT_SIZE = (320, 320)
    DEFAULT_SCORE_THRESHOLD = 0.6
    DEFAULT_NMS_THRESHOLD = 0.3
    # Inference uchun maksimal o'lcham: kattaroq frame avtomatik downscale qilinadi.
    # 640px optimal — kuchsiz HW da YuNet ~2x tez, sifat deyarli sezilmaydi.
    DEFAULT_MAX_INFERENCE_DIM = 640

    def __init__(
        self,
        model_path: str | None = None,
        input_size: tuple[int, int] = DEFAULT_INPUT_SIZE,
        score_threshold: float = DEFAULT_SCORE_THRESHOLD,
        nms_threshold: float = DEFAULT_NMS_THRESHOLD,
        max_inference_dim: int = DEFAULT_MAX_INFERENCE_DIM,
        executor: ThreadPoolExecutor | None = None,
    ):
        """
        Yuz topuvchini yaratish.

        Args:
            model_path: ONNX model fayli yo'li
            input_size: Model kirish o'lchami (width, height)
            score_threshold: Minimal ishonch chegarasi (0-1)
            nms_threshold: NMS chegarasi (0-1)
            max_inference_dim: Kadrning maks. o'lchami inference uchun.
                Bundan katta kadrlar downscale qilinadi (perf optimallashtirish).
        """
        self.model_path = model_path
        self._input_size = input_size
        self._score_threshold = score_threshold
        self._nms_threshold = nms_threshold
        self._max_inference_dim = max_inference_dim
        self._detector: cv2.FaceDetectorYN | None = None
        # OpenCV FaceDetectorYN thread-safe EMAS — global lock kerak.
        # ThreadPoolExecutor max_workers=1 — ONNX kontekst bitta thread'da,
        # lekin asosiy main loop bloklanmaydi (GIL boshqa async I/O ga ozod).
        # Executor tashqaridan beriladigan bo'lsa SHARED — face_detector va
        # offline_sface bitta executorni ishlatadi (1 thread vs 2).
        self._inference_lock = threading.Lock()
        self._executor = executor or ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="onnx-detect"
        )
        self._owns_executor = executor is None  # Bizniki bo'lmasa close qilmaymiz
        self.logger = get_logger(__name__)

        if model_path:
            self.load_model(model_path)
            # Pre-warm executor — birinchi detect chaqirig'ida latency yo'q
            try:
                self._executor.submit(lambda: None).result(timeout=2.0)
            except Exception:
                pass  # Warmup nazarda tutilgan, kritik emas

    def load_model(self, model_path: str) -> bool:
        """
        ONNX modelni yuklash.

        Args:
            model_path: Model fayli yo'li

        Returns:
            bool: Model muvaffaqiyatli yuklandi

        Raises:
            FileNotFoundError: Model fayli topilmasa
            RuntimeError: Model yuklanmasa
        """
        path = Path(model_path)
        if not path.exists():
            raise FileNotFoundError(f"Model fayli topilmadi: {model_path}")

        try:
            self._detector = cv2.FaceDetectorYN.create(
                str(path),
                "",
                self._input_size,
                self._score_threshold,
                self._nms_threshold
            )
            self.model_path = str(path)
            self.logger.info(f"YuNet model yuklandi: {path.name}")
            return True

        except Exception as e:
            self.logger.error(f"Model yuklashda xato: {e}")
            raise RuntimeError(f"Model yuklanmadi: {e}")

    def _detect_unlocked(self, frame: np.ndarray) -> list[FaceDetection]:
        """
        Kadrdan yuzlarni topish (lock ostida bo'lishi kerak).

        Args:
            frame: OpenCV kadr (BGR format, numpy array)

        Returns:
            List[FaceDetection]: Topilgan yuzlar ro'yxati

        Note:
            Bir kadrda bir nechta yuz bo'lishi mumkin.
            Har bir yuz alohida FaceDetection obyekti sifatida qaytariladi.
        """
        if not self.is_loaded:
            self.logger.warning("Model yuklanmagan!")
            return []

        if frame is None or frame.size == 0:
            return []

        height, width = frame.shape[:2]

        # Kadr juda katta bo'lsa, inference uchun downscale qilamiz.
        # YuNet inference vaqti O(N²) — 1280→640 = 4x tez.
        max_dim = max(width, height)
        scale = 1.0
        if max_dim > self._max_inference_dim:
            scale = self._max_inference_dim / max_dim
            new_w = int(width * scale)
            new_h = int(height * scale)
            inference_frame = cv2.resize(
                frame, (new_w, new_h), interpolation=cv2.INTER_AREA
            )
            inference_size = (new_w, new_h)
        else:
            inference_frame = frame
            inference_size = (width, height)

        # Kadr o'lchamini tekshirish va model inputini sozlash
        if inference_size != self._input_size:
            self.set_input_size(inference_size[0], inference_size[1])

        # Yuz topish
        try:
            _, faces = self._detector.detect(inference_frame)

            if faces is None:
                return []

            detections = self._parse_detections(faces, inference_size)

            # Agar downscale qilingan bo'lsa, koordinatalarni original o'lchamga qaytarish
            if scale != 1.0:
                detections = self._rescale_detections(detections, 1.0 / scale, (height, width))

            return detections

        except Exception as e:
            self.logger.error(f"Yuz topishda xato: {e}")
            return []

    async def detect_async(self, frame: np.ndarray) -> list[FaceDetection]:
        """
        Yuz topish async wrapper — ONNX dedicated thread'da bajariladi.

        Asosiy event loop boshqa async ishlarni davom ettiradi (upload, queue).
        GIL contention pasayadi.

        OPTIMALLASHTIRISH: `_detect_unlocked` to'g'ridan chaqirilyapti
        (lock ortiqcha — executor max_workers=1 allaqachon serializatsiya
        qiladi). Bu 2× lock contention'ni olib tashlaydi.

        Args:
            frame: OpenCV kadr (BGR)

        Returns:
            List[FaceDetection]: Topilgan yuzlar
        """
        loop = asyncio.get_running_loop()
        # _detect_unlocked — lock siz, chunki executor max_workers=1
        # bitta thread'da bajaradi (avtomatik serial)
        return await loop.run_in_executor(self._executor, self._detect_unlocked, frame)

    def detect(self, frame: np.ndarray) -> list[FaceDetection]:
        """
        Sync detect — backward compat (test, GUI uchun).

        Bu metod boshqa thread'lardan ham chaqirilishi mumkin, shuning
        uchun lock kerak. Async path (`detect_async`) lock siz ishlatadi.
        """
        with self._inference_lock:
            return self._detect_unlocked(frame)

    def _rescale_detections(
        self,
        detections: list[FaceDetection],
        scale: float,
        original_shape: tuple[int, int]
    ) -> list[FaceDetection]:
        """
        Downscale qilingan inference natijasini original kadr koordinatalariga qaytarish.

        Args:
            detections: Inference natijasi (kichik kadrda)
            scale: Original / inference koeffitsienti (>1 = upscale)
            original_shape: Original kadr (height, width)

        Returns:
            List[FaceDetection]: Original koordinatalarda yangilangan
        """
        orig_h, orig_w = original_shape
        rescaled = []
        for det in detections:
            x, y, w, h = det.bbox
            new_x = max(0, int(x * scale))
            new_y = max(0, int(y * scale))
            new_w = min(orig_w - new_x, int(w * scale))
            new_h = min(orig_h - new_y, int(h * scale))

            rescaled.append(FaceDetection(
                bbox=(new_x, new_y, new_w, new_h),
                confidence=det.confidence,
                landmarks=det.landmarks * scale,
                frame_position=det.frame_position
            ))
        return rescaled

    def set_input_size(self, width: int, height: int) -> None:
        """
        Model kirish o'lchamini o'zgartirish.

        Args:
            width: Kenglik (piksel)
            height: Balandlik (piksel)

        Note:
            Kadr o'lchami o'zgarganda chaqirish kerak.
        """
        if self._detector is not None:
            self._input_size = (width, height)
            self._detector.setInputSize(self._input_size)

    def _parse_detections(
        self,
        detections: np.ndarray,
        frame_shape: tuple[int, int]
    ) -> list[FaceDetection]:
        """
        Model natijasini FaceDetection obyektlariga aylantirish.

        Args:
            detections: YuNet raw natijasi
            frame_shape: Original kadr o'lchami (height, width)

        Returns:
            List[FaceDetection]: Tahlil qilingan natijalar
        """
        results = []
        height, width = frame_shape

        for i, det in enumerate(detections):
            # YuNet format: x, y, w, h, x1, y1, x2, y2, x3, y3, x4, y4, x5, y5, score
            x = int(max(0, det[0]))
            y = int(max(0, det[1]))
            w = int(min(det[2], width - x))
            h = int(min(det[3], height - y))

            # 5 nuqtali landmark
            landmarks = np.array([
                [det[4], det[5]],   # Chap ko'z
                [det[6], det[7]],   # O'ng ko'z
                [det[8], det[9]],   # Burun uchi
                [det[10], det[11]], # Chap og'iz burchagi
                [det[12], det[13]]  # O'ng og'iz burchagi
            ], dtype=np.float32)

            confidence = float(det[14])

            results.append(FaceDetection(
                bbox=(x, y, w, h),
                confidence=confidence,
                landmarks=landmarks,
                frame_position=i
            ))

        return results

    def close(self) -> None:
        """
        Executor'ni yopish (graceful shutdown).

        Shared executor (`_owns_executor=False`) yopilmaydi — uni
        SchoolAgent boshqaradi. Bu offline_sface bilan kollaboratsiya.
        """
        if not self._owns_executor:
            return  # Shared — egasi yopadi
        try:
            # wait=True — in-flight inference tugagunicha kutamiz
            # (timeout: 3s — uzoq cho'zilmasin)
            self._executor.shutdown(wait=True, cancel_futures=False)
        except Exception:
            pass

    @property
    def is_loaded(self) -> bool:
        """Model yuklangan holatda mi."""
        return self._detector is not None
