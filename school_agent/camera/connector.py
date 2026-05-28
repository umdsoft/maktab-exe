"""
Kamera konektori - RTSP video oqimga ulanish.

Bu modul quyidagi vazifalarni bajaradi:
- RTSP kameralarga OpenCV orqali ulanish
- Uzilishda avtomatik qayta ulanish (exponential backoff)
- Ulanish holatini boshqa modullarga xabar qilish
- TCP transport (UDP emas - kadr yo'qotmaslik uchun)

Texnik xususiyatlar:
- Backend: cv2.CAP_FFMPEG
- Har kamera alohida thread da ishlaydi
- RTSP uzilsa: 5, 10, 20, 30 sek kutib qayta ulanadi
- Ulanish holati net_monitor va tray ga xabar qilinadi

Example:
    connector = CameraConnector(camera_config)
    connector.start()

    while True:
        frame = connector.get_frame()
        if frame is not None:
            process_frame(frame)

    connector.stop()

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import time
import threading
from typing import Optional, Callable
from dataclasses import dataclass
from enum import Enum
from queue import Queue, Empty

import cv2
import numpy as np

from config.config_manager import CameraConfig
from utils.logger import get_logger
from core.frame_bus import get_frame_bus


class ConnectionState(Enum):
    """Kamera ulanish holatlari."""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    ERROR = "error"


@dataclass
class FrameData:
    """
    Kadr ma'lumotlari.

    Attributes:
        frame: OpenCV kadr (numpy array, BGR format)
        camera_id: Kamera identifikatori
        timestamp: Kadr olingan vaqt (Unix timestamp)
        frame_number: Kadr raqami
    """
    frame: np.ndarray
    camera_id: str
    timestamp: float
    frame_number: int


class CameraConnector:
    """
    RTSP kameraga ulanish va kadr olish.

    Har bir kamera uchun alohida thread ishga tushiriladi.
    Ulanish uzilsa avtomatik qayta ulanadi (exponential backoff).

    Attributes:
        config: Kamera konfiguratsiyasi
        state: Joriy ulanish holati
        _capture: OpenCV VideoCapture obyekti
        _thread: Kadr olish thread'i
        _frame_queue: Olingan kadrlar navbati
        _running: Thread ishlayotganini ko'rsatuvchi flag
        _state_callback: Holat o'zgarganda chaqiriladigan funksiya

    Example:
        config = CameraConfig(id="cam-1", name="Kirish", rtsp="rtsp://...")
        connector = CameraConnector(config)
        connector.on_state_change(callback_function)
        connector.start()
    """

    # Qayta ulanish kutish vaqtlari (sekundlarda)
    RECONNECT_DELAYS = [5, 10, 20, 30, 30, 30]

    def __init__(self, config: CameraConfig, frame_queue_size: int = 30):
        """
        Kamera konektorini yaratish.

        Args:
            config: Kamera konfiguratsiyasi (id, name, rtsp)
            frame_queue_size: Kadr navbati maksimal hajmi
        """
        self.config = config
        self.state = ConnectionState.DISCONNECTED
        self._capture: Optional[cv2.VideoCapture] = None
        self._thread: Optional[threading.Thread] = None
        self._frame_queue: Queue[FrameData] = Queue(maxsize=frame_queue_size)
        self._running = False
        self._state_callback: Optional[Callable[[ConnectionState], None]] = None
        self._frame_number = 0
        self._reconnect_attempt = 0
        self.logger = get_logger(__name__)

    def start(self) -> bool:
        """
        Kamera thread'ini ishga tushirish.

        Returns:
            bool: Thread muvaffaqiyatli ishga tushdi
        """
        if self._running:
            self.logger.warning(f"Kamera {self.config.id} allaqachon ishlayapti")
            return False

        self._running = True
        self._frame_number = 0
        self._reconnect_attempt = 0

        self._thread = threading.Thread(
            target=self._capture_loop,
            name=f"Camera-{self.config.id}",
            daemon=True
        )
        self._thread.start()

        self.logger.info(f"Kamera {self.config.id} thread ishga tushdi")
        return True

    def stop(self) -> None:
        """Kamerani to'xtatish va resurslarni ozod qilish."""
        if not self._running:
            return

        self.logger.info(f"Kamera {self.config.id} to'xtatilmoqda...")
        self._running = False

        # Thread'ni kutish
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)

        # Ulanishni yopish
        self._disconnect()

        # Navbatni tozalash
        while not self._frame_queue.empty():
            try:
                self._frame_queue.get_nowait()
            except Empty:
                break

        self._set_state(ConnectionState.DISCONNECTED)
        self.logger.info(f"Kamera {self.config.id} to'xtatildi")

    def get_frame(self, timeout: float = 1.0) -> Optional[FrameData]:
        """
        Navbatdan kadr olish.

        Args:
            timeout: Kutish vaqti (sekundlarda)

        Returns:
            FrameData yoki None (navbat bo'sh bo'lsa)
        """
        try:
            return self._frame_queue.get(timeout=timeout)
        except Empty:
            return None

    def on_state_change(self, callback: Callable[[ConnectionState], None]) -> None:
        """
        Holat o'zgarishi callback'ini o'rnatish.

        Args:
            callback: Holat o'zgarganda chaqiriladigan funksiya
        """
        self._state_callback = callback

    def _set_state(self, state: ConnectionState) -> None:
        """
        Ulanish holatini o'zgartirish va callback chaqirish.

        Args:
            state: Yangi holat
        """
        old_state = self.state
        self.state = state

        if old_state != state:
            self.logger.info(f"Kamera {self.config.id}: {old_state.value} -> {state.value}")

            if self._state_callback:
                try:
                    self._state_callback(state)
                except Exception as e:
                    self.logger.error(f"State callback xatosi: {e}")

    def _connect(self) -> bool:
        """
        RTSP kameraga ulanish.

        Returns:
            bool: Ulanish muvaffaqiyatli
        """
        self._set_state(ConnectionState.CONNECTING)

        try:
            # OpenCV VideoCapture yaratish (FFMPEG backend, TCP transport)
            self._capture = cv2.VideoCapture(
                self.config.rtsp,
                cv2.CAP_FFMPEG
            )

            # Bufer 1 — eng so'nggi kadr (stale frame yo'q, latency past)
            self._capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)

            # Ulanish tekshirish
            if not self._capture.isOpened():
                self.logger.error(f"Kamera {self.config.id} ulanmadi: {self.config.name}")
                self._set_state(ConnectionState.ERROR)
                return False

            # Test kadr olish
            ret, frame = self._capture.read()
            if not ret or frame is None:
                self.logger.error(f"Kamera {self.config.id} dan kadr olinmadi")
                self._disconnect()
                self._set_state(ConnectionState.ERROR)
                return False

            # Muvaffaqiyatli ulanish
            self._reconnect_attempt = 0
            self._set_state(ConnectionState.CONNECTED)
            self.logger.info(f"Kamera {self.config.id} ulandi: {self.config.name}")
            return True

        except Exception as e:
            self.logger.error(f"Kamera {self.config.id} ulanish xatosi: {e}")
            self._disconnect()
            self._set_state(ConnectionState.ERROR)
            return False

    def _disconnect(self) -> None:
        """Kamera ulanishini yopish."""
        if self._capture is not None:
            try:
                self._capture.release()
            except Exception as e:
                self.logger.error(f"Kamera yopishda xato: {e}")
            finally:
                self._capture = None

    def _capture_loop(self) -> None:
        """
        Kadr olish tsikli (thread'da ishlaydi).

        Kameradan uzluksiz kadr oladi va navbatga qo'shadi.
        Xatolik bo'lsa qayta ulanishga harakat qiladi.
        """
        # Dastlabki ulanish
        if not self._connect():
            self._handle_reconnect()

        consecutive_failures = 0
        max_failures = 10  # Ketma-ket xatolik chegarasi

        while self._running:
            # Ulanish holatini tekshirish
            if self._capture is None or not self._capture.isOpened():
                self._handle_reconnect()
                continue

            try:
                # Kadr olish
                ret, frame = self._capture.read()

                if not ret or frame is None:
                    consecutive_failures += 1
                    self.logger.warning(
                        f"Kamera {self.config.id}: kadr olinmadi ({consecutive_failures}/{max_failures})"
                    )

                    if consecutive_failures >= max_failures:
                        self.logger.error(f"Kamera {self.config.id}: juda ko'p xatolik, qayta ulanish")
                        self._disconnect()
                        self._handle_reconnect()
                        consecutive_failures = 0
                    continue

                # Muvaffaqiyatli kadr
                consecutive_failures = 0
                self._frame_number += 1

                # FrameData yaratish
                frame_data = FrameData(
                    frame=frame,
                    camera_id=self.config.id,
                    timestamp=time.time(),
                    frame_number=self._frame_number
                )

                # Navbatga qo'shish (to'lgan bo'lsa eski kadrni olib tashlash)
                if self._frame_queue.full():
                    try:
                        self._frame_queue.get_nowait()
                    except Empty:
                        pass

                self._frame_queue.put_nowait(frame_data)

                # Frame Bus'ga ham publish — MJPEG viewer'lar shu yerdan o'qiydi
                # (kamera bir marta ochiladi, N ta viewer bittadan oladi).
                # 2 ta key: camera_id (agent uchun) + rtsp URL (web uchun).
                try:
                    bus = get_frame_bus()
                    bus.publish(self.config.id, frame)
                    bus.publish(self.config.rtsp, frame)
                except Exception as e:
                    self.logger.debug(f"Frame bus publish xatosi: {e}")

            except Exception as e:
                self.logger.error(f"Kamera {self.config.id} kadr olish xatosi: {e}")
                consecutive_failures += 1

                if consecutive_failures >= max_failures:
                    self._disconnect()
                    self._handle_reconnect()
                    consecutive_failures = 0

        # Tsikl tugagach ulanishni yopish
        self._disconnect()

    def _handle_reconnect(self) -> None:
        """
        Qayta ulanish mantiqini boshqarish.

        Exponential backoff: 5, 10, 20, 30, 30, 30... sekund kutish.
        """
        if not self._running:
            return

        self._set_state(ConnectionState.RECONNECTING)

        # Kutish vaqtini hisoblash
        delay_index = min(self._reconnect_attempt, len(self.RECONNECT_DELAYS) - 1)
        delay = self.RECONNECT_DELAYS[delay_index]

        self.logger.info(
            f"Kamera {self.config.id}: {delay} sek kutib qayta ulanish "
            f"(urinish #{self._reconnect_attempt + 1})"
        )

        # Kutish (thread'ni to'xtatish uchun qisqa intervalda tekshirish)
        waited = 0
        while waited < delay and self._running:
            time.sleep(0.5)
            waited += 0.5

        if not self._running:
            return

        # Qayta ulanish
        self._reconnect_attempt += 1
        if self._connect():
            self.logger.info(f"Kamera {self.config.id}: qayta ulandi")
        else:
            self.logger.warning(
                f"Kamera {self.config.id}: qayta ulanish muvaffaqiyatsiz"
            )

    @property
    def is_connected(self) -> bool:
        """Kamera ulangan holatda mi."""
        return self.state == ConnectionState.CONNECTED

    @property
    def queue_size(self) -> int:
        """Navbatdagi kadrlar soni."""
        return self._frame_queue.qsize()
