"""
Kadr tanlovchisi - chastota boshqaruvi va harakat aniqlash.

Bu modul quyidagi vazifalarni bajaradi:
- Belgilangan FPS bo'yicha kadr tanlash (har kadrni emas)
- Harakat aniqlash (background subtraction)
- Harakat bo'lsa FPS ni oshirish, tinch bo'lsa pasaytirish
- Protsessor yukini minimallashtirish

Maqsad: i3 protsessor + 4GB RAM da ham barqaror ishlash.

Ishlash tartibi:
1. Kameradan kadr keladi
2. Harakat tekshiriladi (MOG2 background subtraction)
3. Harakat bor: motion_boost_fps (5 FPS)
4. Harakat yo'q: oddiy fps (2 FPS)
5. FPS bo'yicha kadr tanlanadi yoki tashlanadi

Example:
    sampler = FrameSampler(fps=2, motion_boost_fps=5)

    for frame in camera_frames:
        if sampler.should_process(frame):
            process_frame(frame)

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import time
from dataclasses import dataclass

import cv2
import numpy as np

from config.config_manager import SamplingConfig
from utils.logger import get_logger


@dataclass
class SamplerStats:
    """
    Kadr tanlovchi statistikasi.

    Attributes:
        total_frames: Jami kelgan kadrlar
        processed_frames: Qayta ishlangan kadrlar
        skipped_frames: Tashlab yuborilgan kadrlar
        motion_events: Harakat aniqlangan holatlar soni
        current_fps: Joriy tanlash chastotasi
    """
    total_frames: int = 0
    processed_frames: int = 0
    skipped_frames: int = 0
    motion_events: int = 0
    current_fps: float = 2.0


class FrameSampler:
    """
    Kadr tanlovchisi - FPS boshqaruvi va harakat aniqlash.

    Har kadrni qayta ishlash o'rniga, belgilangan chastotada
    kadrlarni tanlab qayta ishlaydi. Harakat aniqlansa chastota
    oshiriladi (motion_boost).

    Attributes:
        config: Kadr tanlash konfiguratsiyasi
        _bg_subtractor: OpenCV BackgroundSubtractor (MOG2)
        _last_process_time: Oxirgi qayta ishlash vaqti
        _motion_detected: Harakat aniqlangan holat
        _motion_cooldown: Harakat to'xtagandan keyin kutish
        stats: Statistika ma'lumotlari

    Example:
        config = SamplingConfig(fps=2, motion_boost_fps=5)
        sampler = FrameSampler(config)

        while True:
            frame = camera.get_frame()
            if sampler.should_process(frame):
                faces = detector.detect(frame)
    """

    # Harakat aniqlash parametrlari
    MOTION_THRESHOLD = 1000  # Minimal harakat piksellari
    MOTION_COOLDOWN = 3.0    # Harakat to'xtagandan keyin kutish (sek)
    MOTION_CHECK_INTERVAL = 0.5  # MOG2 har 0.5 sek (~2 Hz) — CPU tejaladi

    def __init__(self, config: SamplingConfig | None = None):
        """
        Kadr tanlovchini yaratish.

        Args:
            config: Kadr tanlash sozlamalari (None bo'lsa default)
        """
        self.config = config or SamplingConfig()
        # history=200 — RAM ~15 MB pasayadi, motion sezgirligi yetarli
        self._bg_subtractor = cv2.createBackgroundSubtractorMOG2(
            history=200,
            varThreshold=16,
            detectShadows=False
        )
        self._last_process_time = 0.0
        self._motion_detected = False
        self._motion_last_time = 0.0
        self._last_motion_check = 0.0  # MOG2 throttle
        self.stats = SamplerStats()
        self.logger = get_logger(__name__)

    def should_process(self, frame: np.ndarray) -> bool:
        """
        Kadrni qayta ishlash kerakligini aniqlash.

        FPS va harakat holatiga qarab qaror qabul qiladi.

        Optimallashtirish (v2.1):
            Motion detection (MOG2) **HAR KADRDA emas**, balki har
            ~0.5 sek da bir marta ishlaydi (~500ms). Bu CPU isrofini
            kamaytiradi (oldin: 30 FPS kadr × MOG2 = 5-10 ms × 30 = 200ms/sek;
            yangi: 2 marta/sek × 5-10ms = 20ms/sek).

        Args:
            frame: OpenCV kadr (numpy array)

        Returns:
            bool: Kadrni qayta ishlash kerak
        """
        self.stats.total_frames += 1
        current_time = time.time()

        # Motion detection — har 0.5 sek da bir marta (CPU isrof oldini olish)
        if current_time - self._last_motion_check >= self.MOTION_CHECK_INTERVAL:
            self._last_motion_check = current_time
            motion = self.detect_motion(frame)
            if motion:
                self._motion_detected = True
                self._motion_last_time = current_time
                self.stats.motion_events += 1

        # Cooldown tekshirish
        if self._motion_detected:
            time_since_motion = current_time - self._motion_last_time
            if time_since_motion > self.MOTION_COOLDOWN:
                self._motion_detected = False

        # FPS bo'yicha kadr tanlash
        interval = self._get_frame_interval()
        time_since_last = current_time - self._last_process_time

        if time_since_last >= interval:
            self._last_process_time = current_time
            self.stats.processed_frames += 1
            return True
        else:
            self.stats.skipped_frames += 1
            return False

    def detect_motion(self, frame: np.ndarray) -> bool:
        """
        Kadrda harakat borligini aniqlash.

        Background subtraction (MOG2) algoritmi yordamida
        harakatdagi piksellar sonini hisoblaydi.

        Args:
            frame: OpenCV kadr

        Returns:
            bool: Harakat aniqlandi
        """
        if frame is None or frame.size == 0:
            return False

        try:
            # Kadrni kichraytirish (tezlik uchun) — INTER_AREA downsample uchun 2-3x tez
            small_frame = cv2.resize(frame, (320, 240), interpolation=cv2.INTER_AREA)

            # Background subtraction
            fg_mask = self._bg_subtractor.apply(small_frame)

            # Shovqinni tozalash
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
            fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_OPEN, kernel)
            fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_CLOSE, kernel)

            # Harakat piksellarini hisoblash
            motion_pixels = cv2.countNonZero(fg_mask)

            return motion_pixels > self.MOTION_THRESHOLD

        except Exception as e:
            self.logger.error(f"Harakat aniqlash xatosi: {e}")
            return False

    def _get_current_fps(self) -> float:
        """
        Joriy FPS ni aniqlash.

        Harakat holati va cooldown ga qarab FPS qaytaradi.

        Returns:
            float: Joriy FPS qiymati
        """
        if self._motion_detected:
            return float(self.config.motion_boost_fps)
        return float(self.config.fps)

    def _get_frame_interval(self) -> float:
        """
        Kadrlar orasidagi minimal vaqt (sekundlarda).

        Returns:
            float: Minimal interval (1/fps)
        """
        fps = self._get_current_fps()
        if fps <= 0:
            fps = 2.0  # Default
        return 1.0 / fps

    def reset(self) -> None:
        """Tanlovchi holatini boshlang'ich holatga qaytarish."""
        self._bg_subtractor = cv2.createBackgroundSubtractorMOG2(
            history=200,
            varThreshold=16,
            detectShadows=False
        )
        self._last_process_time = 0.0
        self._motion_detected = False
        self._motion_last_time = 0.0
        self._last_motion_check = 0.0
        self.stats = SamplerStats()

    def get_stats(self) -> SamplerStats:
        """
        Statistika ma'lumotlarini olish.

        Returns:
            SamplerStats: Joriy statistika
        """
        self.stats.current_fps = self._get_current_fps()
        return self.stats
