"""
Maktab Video Monitoring Agent - Asosiy kirish nuqtasi va orkestrator.

Bu modul barcha komponentlarni birlashtiradi va asosiy ish tsiklini boshqaradi:
- Kameralardan kadr olish
- Yuz topish va sifat tekshiruvi
- Online/Offline rejimda ishlash
- Navbatni markazga yuborish

Arxitektura: B+ (Online + Offline lokal tanish)
Texnologiya: Python 3.11 + OpenCV 4.10+

Ishga tushirish:
    python main.py          # Oddiy rejim
    python main.py --debug  # Debug rejim
    python main.py --tray   # Tray ilovasi bilan

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import sys
import signal
import argparse
import asyncio
import threading
from pathlib import Path
from typing import Optional, Dict, List

import cv2

# OpenCV ichki thread pulini cheklash — Python GIL bilan kurashmasin.
# Bir thread, lekin SIMD optimallashtirish saqlanadi.
# Multi-camera holatda CPU% sezilarli pasayadi.
cv2.setNumThreads(1)
cv2.setUseOptimized(True)

# Modul importlari
from config.config_manager import ConfigManager, CameraConfig
from camera.connector import CameraConnector
from camera.frame_sampler import FrameSampler
from detection.face_detector import FaceDetector
from detection.quality_filter import QualityFilter
from detection.cropper import FaceCropper
from recognition.offline_sface import OfflineSFace
from recognition.local_db import LocalDatabase
from face_queue.local_queue import LocalQueue
from network.api_client import APIClient
from network.net_monitor import NetworkMonitor
from network.sync_manager import SyncManager
from utils.logger import setup_logger, get_logger

# Opsional importlar
try:
    from updater.auto_updater import AutoUpdater
except ImportError:
    AutoUpdater = None

try:
    from tray.tray_app import TrayApp
except ImportError:
    TrayApp = None


class SchoolAgent:
    """
    Maktab monitoring agentining asosiy klassi.

    Barcha komponentlarni yaratadi, ulaydi va asosiy ish tsiklini
    boshqaradi. Bir tsikl:
    1. Kameradan kadr olish
    2. Yuz topish (YuNet)
    3. Sifat filtri
    4. Kesish + JPEG
    5. Online: markazga yuborish / Offline: lokal tanish + navbat

    Attributes:
        config: Konfiguratsiya menejeri
        cameras: Kamera konektorlari ro'yxati
        detector: Yuz topuvchi (YuNet)
        quality_filter: Sifat filtri
        cropper: Yuz kesuvchi
        offline_recognizer: Offline tanuvchi (SFace)
        local_db: Lokal vektor bazasi
        queue: Lokal navbat (SQLite)
        api_client: Markaziy server API klienti
        net_monitor: Internet holati kuzatuvchisi
        sync_manager: Online/Offline rejim boshqaruvchisi
        updater: Avtomatik yangilovchi
        tray: System tray ilovasi
    """

    def __init__(self, config_path: str = "config.json"):
        """
        Agent komponentlarini ishga tushirish.

        Args:
            config_path: Konfiguratsiya fayli yo'li
        """
        self.logger = get_logger(__name__)
        self._running = False
        self._main_thread: Optional[threading.Thread] = None

        # Konfiguratsiya
        self.config = ConfigManager(config_path)
        self.config.load()
        self.logger.info(f"Konfiguratsiya yuklandi: {self.config.school_code}")

        # Model yo'llari
        base_path = Path(__file__).parent
        yunet_path = base_path / "assets" / "models" / "face_detection_yunet_2023mar.onnx"
        sface_path = base_path / "assets" / "models" / "face_recognition_sface_2021dec.onnx"

        # Yuz topuvchi (YuNet)
        self.detector = FaceDetector(str(yunet_path))
        self.logger.info("YuNet model yuklandi")

        # Sifat filtri
        self.quality_filter = QualityFilter(self.config.quality)

        # Yuz kesuvchi
        self.cropper = FaceCropper(self.config.school_code)

        # Offline tanuvchi (SFace)
        self.offline_recognizer = OfflineSFace(
            str(sface_path),
            self.config.offline.match_threshold
        )
        self.logger.info("SFace model yuklandi")

        # Lokal vektor bazasi
        data_path = base_path / "data"
        self.local_db = LocalDatabase(str(data_path / "local_vectors.db"))

        # Lokal navbat
        self.queue = LocalQueue(
            str(data_path / "queue.db"),
            self.config.queue.retention_days,
            self.config.queue.max_disk_gb
        )

        # API klient
        self.api_client = APIClient(
            self.config.server_url,
            self.config.client_id,
            self.config.client_secret,
            self.config.upload.batch_size,
            self.config.upload.max_retry
        )

        # Tarmoq monitori
        self.net_monitor = NetworkMonitor(self.api_client)

        # Sinxronlash menejeri
        self.sync_manager = SyncManager(
            self.api_client,
            self.net_monitor,
            self.queue,
            self.offline_recognizer,
            self.local_db
        )

        # Kamera konektorlari
        self.cameras: Dict[str, CameraConnector] = {}
        self.samplers: Dict[str, FrameSampler] = {}

        for cam_config in self.config.cameras:
            connector = CameraConnector(cam_config)
            sampler = FrameSampler(self.config.sampling)
            self.cameras[cam_config.id] = connector
            self.samplers[cam_config.id] = sampler

        # Updater va Tray (opsional)
        self.updater = None
        self.tray = None

        self.logger.info(f"Agent inicializatsiya tugadi, {len(self.cameras)} ta kamera")

    def start(self) -> None:
        """Agentni ishga tushirish (barcha komponentlar)."""
        if self._running:
            self.logger.warning("Agent allaqachon ishlayapti")
            return

        self.logger.info("Agent ishga tushmoqda...")
        self._running = True

        # Signal handlerlarni o'rnatish
        signal.signal(signal.SIGINT, self._handle_signal)
        signal.signal(signal.SIGTERM, self._handle_signal)

        # Tarmoq monitorini ishga tushirish
        self.net_monitor.start()

        # Sinxronlash menejerini ishga tushirish
        self.sync_manager.start()

        # Kameralarni ishga tushirish
        for cam_id, connector in self.cameras.items():
            connector.start()
            self.logger.info(f"Kamera {cam_id} ishga tushdi")

        # Asosiy tsiklni boshlash
        self._main_thread = threading.Thread(
            target=self._main_loop,
            name="MainLoop",
            daemon=True
        )
        self._main_thread.start()

        self.logger.info("Agent to'liq ishga tushdi")

        # Blocking - signal kutish
        try:
            while self._running:
                self._main_thread.join(timeout=1.0)
                if not self._main_thread.is_alive():
                    break
        except KeyboardInterrupt:
            self.logger.info("Keyboard interrupt qabul qilindi")
            self.stop()

    def stop(self) -> None:
        """Agentni to'xtatish (graceful shutdown)."""
        if not self._running:
            return

        self.logger.info("Agent to'xtatilmoqda...")
        self._running = False

        # Kameralarni to'xtatish
        for cam_id, connector in self.cameras.items():
            connector.stop()
            self.logger.info(f"Kamera {cam_id} to'xtatildi")

        # Sinxronlash menejerini to'xtatish
        self.sync_manager.stop()

        # Tarmoq monitorini to'xtatish
        self.net_monitor.stop()

        # API klientini yopish
        asyncio.run(self.api_client.close())

        # Bazalarni yopish
        self.local_db.close()
        self.queue.close()

        # Navbatni tozalash
        self.queue.cleanup()

        self.logger.info("Agent to'xtatildi")

    def _main_loop(self) -> None:
        """Asosiy ish tsikli - kadrlarni qayta ishlash."""
        self.logger.info("Asosiy tsikl boshlandi")

        while self._running:
            for cam_id, connector in self.cameras.items():
                if not connector.is_connected:
                    continue

                # Kadr olish
                frame_data = connector.get_frame(timeout=0.1)
                if frame_data is None:
                    continue

                # FPS bo'yicha tanlash
                sampler = self.samplers.get(cam_id)
                if sampler and not sampler.should_process(frame_data.frame):
                    continue

                # Kadrni qayta ishlash
                try:
                    self._process_frame(cam_id, frame_data.frame)
                except Exception as e:
                    self.logger.error(f"Kadr qayta ishlash xatosi: {e}")

    def _process_frame(self, camera_id: str, frame) -> None:
        """
        Bitta kadrni qayta ishlash.

        Args:
            camera_id: Kamera identifikatori
            frame: OpenCV kadr (numpy array)
        """
        # 1. Yuz topish
        faces = self.detector.detect(frame)

        if not faces:
            return

        self.logger.debug(f"Kamera {camera_id}: {len(faces)} ta yuz topildi")

        # 2. Har bir yuz uchun
        for face in faces:
            # Sifat tekshirish
            quality_result = self.quality_filter.check(frame, face)

            if not quality_result.passed:
                self.logger.debug(
                    f"Yuz tashlanadi: {quality_result.reason.value}"
                )
                continue

            # Yuzni kesish va JPEG qilish
            crop_result = self.cropper.crop(
                frame, face, camera_id, keep_image=True
            )

            if not crop_result.jpeg_data:
                continue

            # Metadata tayyorlash
            metadata = {
                "uuid": crop_result.uuid,
                "school_code": crop_result.metadata.school_code,
                "camera_id": crop_result.metadata.camera_id,
                "captured_at": crop_result.metadata.captured_at,
                "bbox": crop_result.metadata.bbox,
                "frame_hash": crop_result.metadata.frame_hash
            }

            # Online/Offline rejimga qarab qayta ishlash
            try:
                asyncio.run(
                    self.sync_manager.process_face(
                        crop_result.jpeg_data,
                        metadata
                    )
                )
            except Exception as e:
                self.logger.error(f"Yuz yuborish xatosi: {e}")

    def _handle_signal(self, signum: int, frame) -> None:
        """OS signallarini qabul qilish (SIGTERM, SIGINT)."""
        self.logger.info(f"Signal qabul qilindi: {signum}")
        self.stop()


def parse_args() -> argparse.Namespace:
    """Buyruq qatori argumentlarini tahlil qilish."""
    parser = argparse.ArgumentParser(
        description="Maktab Video Monitoring Agent"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Debug rejimni yoqish"
    )
    parser.add_argument(
        "--tray",
        action="store_true",
        help="System tray ilovasi bilan ishga tushirish"
    )
    parser.add_argument(
        "--config",
        type=str,
        default="config.json",
        help="Konfiguratsiya fayli yo'li"
    )
    return parser.parse_args()


def main() -> int:
    """
    Dasturning asosiy funksiyasi.

    Returns:
        int: Chiqish kodi (0 - muvaffaqiyat, 1 - xato)
    """
    args = parse_args()

    # Logger sozlash
    setup_logger(debug=args.debug)
    logger = get_logger(__name__)

    logger.info("Maktab Monitoring Agent ishga tushmoqda...")

    try:
        agent = SchoolAgent(config_path=args.config)
        agent.start()
        return 0
    except Exception as e:
        logger.error(f"Agent ishga tushmadi: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
