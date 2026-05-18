"""
Sifat filtri - yuz sifatini tekshirish.

Bu modul topilgan yuzlarning sifatini tekshiradi va
sifatsiz yuzlarni tashlab yuboradi.

Tekshiruv mezonlari:
1. O'lcham: min_face_px dan kichik -> TASHLANADI
2. Blur: max_blur dan past (Laplacian variance) -> TASHLANADI
3. Poza: max_yaw_deg dan katta burilish -> TASHLANADI

Maqsad: Faqat tanish uchun yaroqli, sifatli yuzlarni
markazga yuborish. Sifatsiz yuzlar trafik va xato
natijalarni kamaytiradi.

Example:
    filter = QualityFilter(config)

    for face in detected_faces:
        result = filter.check(frame, face)
        if result.passed:
            process_face(face)
        else:
            logger.debug(f"Yuz tashlanadi: {result.reason}")

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

from typing import Optional, Tuple
from dataclasses import dataclass
from enum import Enum

import cv2
import numpy as np

from config.config_manager import QualityConfig
from detection.face_detector import FaceDetection
from utils.logger import get_logger

# Blur o'lchashdan oldin yuz shu kanonik o'lchamga keltiriladi
# (rezolyutsiyadan mustaqillik uchun). SFace kirishi bilan bir xil.
_BLUR_CANON_SIZE = 112


class RejectReason(Enum):
    """Yuz tashlanish sabablari."""
    PASSED = "passed"              # Sifat yetarli
    TOO_SMALL = "too_small"        # Juda kichik
    TOO_BLURRY = "too_blurry"      # Juda xira (blur)
    BAD_POSE = "bad_pose"          # Noto'g'ri burchak (poza)
    LOW_CONFIDENCE = "low_conf"    # Ishonch past


@dataclass
class QualityResult:
    """
    Sifat tekshiruvi natijasi.

    Attributes:
        passed: Sifat yetarlimi
        reason: Tashlanish sababi (agar tashlanmasa - PASSED)
        face_size: Yuz o'lchami (piksel)
        blur_score: Blur qiymati (Laplacian variance)
        yaw_angle: Bosh burilish burchagi (gradus)
        confidence: Aniqlash ishonchi
    """
    passed: bool
    reason: RejectReason
    face_size: int = 0
    blur_score: float = 0.0
    yaw_angle: float = 0.0
    confidence: float = 0.0


class QualityFilter:
    """
    Yuz sifati filtri.

    Har bir topilgan yuzni uchta mezon bo'yicha tekshiradi
    va faqat barchasidan o'tgan yuzlarni qoldiradi.

    Attributes:
        config: Sifat filtri konfiguratsiyasi
        _min_face_px: Minimal yuz o'lchami
        _max_blur: Maksimal blur qiymati
        _max_yaw_deg: Maksimal bosh burilish burchagi

    Tekshiruv tartibi:
        1. Ishonch (confidence) >= 0.6
        2. O'lcham (min_face_px) >= 80 piksel
        3. Blur (Laplacian variance) >= 100
        4. Poza (yaw angle) <= 35 gradus

    Example:
        config = QualityConfig(min_face_px=80, max_blur=100, max_yaw_deg=35)
        filter = QualityFilter(config)

        result = filter.check(frame, face_detection)
        if result.passed:
            # Sifatli yuz - qayta ishlash
            pass
    """

    # Ishonch chegarasi
    MIN_CONFIDENCE = 0.6

    def __init__(self, config: Optional[QualityConfig] = None):
        """
        Sifat filtrini yaratish.

        Args:
            config: Sifat filtri sozlamalari (None bo'lsa default)
        """
        self.config = config or QualityConfig()
        self._min_face_px = self.config.min_face_px
        self._max_blur = self.config.max_blur
        self._max_yaw_deg = self.config.max_yaw_deg
        self.logger = get_logger(__name__)

    def check(self, frame: np.ndarray, face: FaceDetection) -> QualityResult:
        """
        Yuz sifatini tekshirish.

        Args:
            frame: Original kadr (BGR format)
            face: Aniqlangan yuz ma'lumotlari

        Returns:
            QualityResult: Tekshiruv natijasi
        """
        # 1. Ishonch tekshirish
        if face.confidence < self.MIN_CONFIDENCE:
            return QualityResult(
                passed=False,
                reason=RejectReason.LOW_CONFIDENCE,
                confidence=face.confidence
            )

        # 2. O'lcham tekshirish
        size_ok, face_size = self.check_size(face)
        if not size_ok:
            return QualityResult(
                passed=False,
                reason=RejectReason.TOO_SMALL,
                face_size=face_size,
                confidence=face.confidence
            )

        # 3. Blur tekshirish
        blur_ok, blur_score = self.check_blur(frame, face)
        if not blur_ok:
            return QualityResult(
                passed=False,
                reason=RejectReason.TOO_BLURRY,
                face_size=face_size,
                blur_score=blur_score,
                confidence=face.confidence
            )

        # 4. Poza tekshirish
        pose_ok, yaw_angle = self.check_pose(face)
        if not pose_ok:
            return QualityResult(
                passed=False,
                reason=RejectReason.BAD_POSE,
                face_size=face_size,
                blur_score=blur_score,
                yaw_angle=yaw_angle,
                confidence=face.confidence
            )

        # Barcha tekshiruvlardan o'tdi
        return QualityResult(
            passed=True,
            reason=RejectReason.PASSED,
            face_size=face_size,
            blur_score=blur_score,
            yaw_angle=yaw_angle,
            confidence=face.confidence
        )

    def check_size(self, face: FaceDetection) -> Tuple[bool, int]:
        """
        Yuz o'lchamini tekshirish.

        Args:
            face: Aniqlangan yuz

        Returns:
            Tuple[bool, int]: (o'tdi, o'lcham_piksel)
        """
        _, _, w, h = face.bbox
        face_size = min(w, h)
        passed = face_size >= self._min_face_px
        return passed, face_size

    def check_blur(self, frame: np.ndarray, face: FaceDetection) -> Tuple[bool, float]:
        """
        Yuz blurini tekshirish (Laplacian variance).

        Laplacian variance qiymati past bo'lsa - yuz xira.
        max_blur dan past qiymat = sifatsiz.

        Args:
            frame: Original kadr
            face: Aniqlangan yuz

        Returns:
            Tuple[bool, float]: (o'tdi, blur_qiymati)
        """
        x, y, w, h = face.bbox

        # Yuz hududini kesish
        face_roi = frame[y:y+h, x:x+w]

        if face_roi.size == 0:
            return False, 0.0

        # Grayscale ga aylantirish
        if len(face_roi.shape) == 3:
            gray = cv2.cvtColor(face_roi, cv2.COLOR_BGR2GRAY)
        else:
            gray = face_roi

        # MUHIM: Laplacian variance yuz O'LCHAMIGA bog'liq. Sobit
        # chegara turli masofadagi (yaqin=400px, uzoq=80px) yuzlarda
        # ishlamaydi - real kalibratsiya buni tasdiqladi. Shuning
        # uchun yuzni KANONIK 112x112 ga keltirib, keyin o'lchaymiz
        # -> chegara rezolyutsiyadan MUSTAQIL bo'ladi.
        canon = cv2.resize(
            gray, (_BLUR_CANON_SIZE, _BLUR_CANON_SIZE),
            interpolation=cv2.INTER_AREA,
        )

        # Laplacian variance hisoblash (kanonik o'lchamda)
        blur_score = self._calculate_laplacian_variance(canon)

        # max_blur - bu minimal qabul qilinadigan variance
        # Katta variance = aniqroq tasvir
        passed = blur_score >= self._max_blur
        return passed, blur_score

    def check_pose(self, face: FaceDetection) -> Tuple[bool, float]:
        """
        Yuz pozasini tekshirish (bosh burilish burchagi).

        5 nuqtali landmark yordamida bosh burilish
        (yaw angle) hisoblanadi.

        Args:
            face: Aniqlangan yuz (landmarks bilan)

        Returns:
            Tuple[bool, float]: (o'tdi, burchak_gradus)
        """
        if face.landmarks is None or len(face.landmarks) < 5:
            return True, 0.0  # Landmark bo'lmasa, tekshirmasdan o'tkazish

        yaw_angle = self._calculate_yaw_angle(face.landmarks)
        passed = abs(yaw_angle) <= self._max_yaw_deg
        return passed, yaw_angle

    def _calculate_laplacian_variance(self, image: np.ndarray) -> float:
        """
        Laplacian variance hisoblash (blur o'lchami).

        Args:
            image: Grayscale tasvir

        Returns:
            float: Variance qiymati (katta = aniqroq)
        """
        if image.size == 0:
            return 0.0

        laplacian = cv2.Laplacian(image, cv2.CV_64F)
        variance = laplacian.var()
        return float(variance)

    def _calculate_yaw_angle(self, landmarks: np.ndarray) -> float:
        """
        Bosh burilish burchagini hisoblash.

        Args:
            landmarks: 5 nuqtali landmark

        Returns:
            float: Yaw burchagi (gradus, -90 dan +90 gacha)
        """
        # Landmark indekslari:
        # 0: Chap ko'z
        # 1: O'ng ko'z
        # 2: Burun uchi

        left_eye = landmarks[0]
        right_eye = landmarks[1]
        nose = landmarks[2]

        # Ko'zlar orasidagi masofa
        eye_distance = np.linalg.norm(right_eye - left_eye)

        if eye_distance < 1e-6:
            return 0.0

        # Ko'zlar markazini topish
        eye_center = (left_eye + right_eye) / 2

        # Burun ko'zlar markazidan qancha siljigan
        nose_offset = nose[0] - eye_center[0]

        # Nisbiy siljishni hisoblash
        relative_offset = nose_offset / eye_distance

        # Burchakka aylantirish (approx)
        # relative_offset = 0 -> 0 gradus (to'g'ri qaragan)
        # relative_offset = 0.5 -> ~45 gradus
        yaw_angle = np.arcsin(np.clip(relative_offset * 2, -1, 1)) * 180 / np.pi

        return float(yaw_angle)
