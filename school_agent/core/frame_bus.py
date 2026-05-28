"""
Frame Bus — kamera kadrlari uchun shared ring buffer.

Muammo (oldin):
    Web MJPEG endpoint har viewer uchun yangi cv2.VideoCapture(rtsp) ochar edi.
    N viewer = N ta RTSP session. Aksariyat kameralar 3-5 ta concurrent
    sessionni qabul qiladi, undan ortig'i kamerani bloklab qo'yardi.

Yechim:
    Asosiy agent kamerani BIR MARTA ochadi (CameraConnector). Har kadr
    FrameBus.publish(camera_id, frame) orqali ring buffer'ga yoziladi.
    MJPEG viewer'lar FrameBus.subscribe(camera_id) orqali oxirgi kadrni
    o'qiydi. N viewer = 1 ta RTSP session.

Arxitektura:
    [CameraConnector] ─publish─▶ [FrameBus(ring=3)] ─subscribe─▶ [N MJPEG client]

Xususiyatlar:
    - Thread-safe (Lock + Event)
    - Subscriber yangi kadrni event bilan kutadi (poll yo'q)
    - Drop-oldest (eski kadr eski subscriber'lar uchun yo'qoladi)
    - Memory cap: kamerasiga 3 ta kadr (~ kichik RAM)

Example:
    bus = get_frame_bus()
    bus.publish("cam-1", frame_ndarray)  # asosiy thread

    # Web request:
    for frame in bus.subscribe("cam-1", timeout=5.0):
        yield_jpeg(frame)
"""

import threading
import time
from typing import Dict, Iterator, Optional, Tuple

import numpy as np

from utils.logger import get_logger


class _CameraChannel:
    """
    Bitta kamera uchun kanal — oxirgi kadr + sync primitive'lar.

    Subscriberlar `version` o'zgarishini kutadi (epoll/select emas, oddiy Event).
    """

    def __init__(self, camera_id: str) -> None:
        self.camera_id = camera_id
        self._lock = threading.Lock()
        self._frame: Optional[np.ndarray] = None
        self._timestamp: float = 0.0
        self._version: int = 0
        # Event yangi kadr kelganda set qilinadi va darhol clear
        # (subscriberlar wait dan keyin yangi kadrni oladi)
        self._new_frame = threading.Condition(self._lock)
        self._subscriber_count: int = 0

    def publish(self, frame: np.ndarray) -> None:
        """Yangi kadrni e'lon qilish."""
        with self._new_frame:
            self._frame = frame
            self._timestamp = time.time()
            self._version += 1
            self._new_frame.notify_all()

    def get_latest(self) -> Tuple[Optional[np.ndarray], float, int]:
        """Joriy kadr (lock siz, snapshot)."""
        with self._lock:
            return self._frame, self._timestamp, self._version

    def wait_for_next(
        self, current_version: int, timeout: float = 1.0
    ) -> Tuple[Optional[np.ndarray], int]:
        """
        Yangi kadrni kutish (current_version dan keyingi).

        Args:
            current_version: Subscriber oxirgi ko'rgan version
            timeout: Maks. kutish (sek)

        Returns:
            (frame, new_version) yoki (None, current_version) — timeout
        """
        with self._new_frame:
            if self._version > current_version and self._frame is not None:
                return self._frame, self._version
            self._new_frame.wait(timeout=timeout)
            if self._version > current_version and self._frame is not None:
                return self._frame, self._version
        return None, current_version

    def increment_subscriber(self) -> None:
        with self._lock:
            self._subscriber_count += 1

    def decrement_subscriber(self) -> None:
        with self._lock:
            self._subscriber_count = max(0, self._subscriber_count - 1)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return self._subscriber_count


class FrameBus:
    """
    Shared frame bus — barcha kameralar uchun pub/sub kanal.

    Singleton — barcha modullar bitta instansiyani ishlatadi
    (get_frame_bus()).
    """

    def __init__(self) -> None:
        self._channels: Dict[str, _CameraChannel] = {}
        self._channels_lock = threading.Lock()
        self.logger = get_logger(__name__)

    def _get_or_create_channel(self, camera_id: str) -> _CameraChannel:
        """Kanal mavjud bo'lmasa yaratish."""
        with self._channels_lock:
            chan = self._channels.get(camera_id)
            if chan is None:
                chan = _CameraChannel(camera_id)
                self._channels[camera_id] = chan
            return chan

    def publish(self, camera_id: str, frame: np.ndarray) -> None:
        """
        Kameradan yangi kadrni e'lon qilish.

        Args:
            camera_id: Kamera identifikatori
            frame: BGR numpy array
        """
        if frame is None or frame.size == 0:
            return
        chan = self._get_or_create_channel(camera_id)
        chan.publish(frame)

    def get_latest(self, camera_id: str) -> Optional[np.ndarray]:
        """
        Kamera oxirgi kadrini olish (kutmasdan).

        Args:
            camera_id: Kamera identifikatori

        Returns:
            ndarray yoki None
        """
        chan = self._channels.get(camera_id)
        if chan is None:
            return None
        frame, _, _ = chan.get_latest()
        return frame

    def subscribe(
        self,
        camera_id: str,
        max_duration: float = 300.0,
        frame_timeout: float = 5.0,
    ) -> Iterator[np.ndarray]:
        """
        Kamera kadrlari iterator (MJPEG generator uchun).

        Args:
            camera_id: Kamera identifikatori
            max_duration: Maksimal subscribe vaqti (resurs himoyasi)
            frame_timeout: Kadr kelmasa shu vaqtdan keyin to'xtaydi

        Yields:
            np.ndarray: Yangi kadrlar (versiya bo'yicha unique)
        """
        chan = self._get_or_create_channel(camera_id)
        chan.increment_subscriber()
        self.logger.debug(
            f"Yangi MJPEG subscriber: {camera_id} "
            f"(jami: {chan.subscriber_count})"
        )

        last_version = 0
        start = time.time()
        try:
            while time.time() - start < max_duration:
                frame, new_version = chan.wait_for_next(last_version, timeout=frame_timeout)
                if frame is None:
                    # Timeout — kamera o'lgan yoki ishga tushmagan
                    self.logger.debug(f"Frame bus timeout: {camera_id}")
                    break
                last_version = new_version
                yield frame
        finally:
            chan.decrement_subscriber()
            self.logger.debug(
                f"MJPEG subscriber ketdi: {camera_id} "
                f"(qoldi: {chan.subscriber_count})"
            )

    def get_subscriber_count(self, camera_id: str) -> int:
        """Kamera uchun aktiv subscriber sonini olish."""
        chan = self._channels.get(camera_id)
        return chan.subscriber_count if chan else 0

    def get_all_stats(self) -> Dict[str, Dict[str, object]]:
        """Barcha kameralar bo'yicha statistika (observability uchun)."""
        result = {}
        for cam_id, chan in self._channels.items():
            frame, ts, version = chan.get_latest()
            result[cam_id] = {
                "subscribers": chan.subscriber_count,
                "last_frame_ts": ts,
                "version": version,
                "has_frame": frame is not None,
            }
        return result


# Singleton instansiya
_BUS_INSTANCE: Optional[FrameBus] = None
_BUS_LOCK = threading.Lock()


def get_frame_bus() -> FrameBus:
    """
    Singleton FrameBus instansiyasini olish.

    Returns:
        FrameBus: Global instansiya
    """
    global _BUS_INSTANCE
    if _BUS_INSTANCE is None:
        with _BUS_LOCK:
            if _BUS_INSTANCE is None:
                _BUS_INSTANCE = FrameBus()
    return _BUS_INSTANCE
