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

from pathlib import Path
from typing import List, Optional, Tuple
from dataclasses import dataclass

import cv2
import numpy as np

from utils.logger import get_logger
from utils.resource import resource_path

# Loyiha ildiziga nisbatan standart model yo'li (dev va EXE uchun)
DEFAULT_YUNET_MODEL = "assets/models/face_detection_yunet_2023mar.onnx"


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
    bbox: Tuple[int, int, int, int]  # x, y, w, h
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

    def __init__(
        self,
        model_path: Optional[str] = None,
        input_size: Tuple[int, int] = DEFAULT_INPUT_SIZE,
        score_threshold: float = DEFAULT_SCORE_THRESHOLD,
        nms_threshold: float = DEFAULT_NMS_THRESHOLD
    ):
        """
        Yuz topuvchini yaratish.

        Args:
            model_path: ONNX model fayli yo'li
            input_size: Model kirish o'lchami (width, height)
            score_threshold: Minimal ishonch chegarasi (0-1)
            nms_threshold: NMS chegarasi (0-1)
        """
        self.model_path = model_path
        self._input_size = input_size
        self._score_threshold = score_threshold
        self._nms_threshold = nms_threshold
        self._detector: Optional[cv2.FaceDetectorYN] = None
        self.logger = get_logger(__name__)

        if model_path:
            self.load_model(model_path)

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
            # Nisbiy yo'l yoki EXE ichida - resource_path orqali aniqlash
            resolved = Path(resource_path(model_path))
            if resolved.exists():
                path = resolved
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
            raise RuntimeError(f"Model yuklanmadi: {e}") from e

    def detect(self, frame: np.ndarray) -> List[FaceDetection]:
        """
        Kadrdan yuzlarni topish.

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

        # Kadr o'lchamini tekshirish va model inputini sozlash
        height, width = frame.shape[:2]
        if (width, height) != self._input_size:
            self.set_input_size(width, height)

        # Yuz topish
        try:
            _, faces = self._detector.detect(frame)

            if faces is None:
                return []

            return self._parse_detections(faces, (height, width))

        except Exception as e:
            self.logger.error(f"Yuz topishda xato: {e}")
            return []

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
        frame_shape: Tuple[int, int]
    ) -> List[FaceDetection]:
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

    @property
    def is_loaded(self) -> bool:
        """Model yuklangan holatda mi."""
        return self._detector is not None
