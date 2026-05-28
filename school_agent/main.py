"""
Maktab Video Monitoring Agent - Asosiy kirish nuqtasi va orkestrator.

Bu modul barcha komponentlarni birlashtiradi va asosiy ish tsiklini boshqaradi:
- Kameralardan kadr olish
- Yuz topish va sifat tekshiruvi
- Online/Offline rejimda ishlash
- Navbatni markazga yuborish

Arxitektura: B+ (Online + Offline lokal tanish)
Texnologiya: Python 3.11+ + OpenCV 4.10+

Konkurrensiya modeli (v2.0):
- Capture: thread per camera (RTSP I/O bound)
- Asosiy loop: thread (frame polling, detection — GIL ostida)
- Async ishlar: YAGONA persistent event loop alohida thread'da
  (sync_manager, api_client, net_monitor)
- Backpressure: semaphore in-flight async tasklar sonini cheklaydi

Ishga tushirish:
    python main.py          # Oddiy rejim
    python main.py --debug  # Debug rejim
    python main.py --tray   # Tray ilovasi bilan

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 2.0.0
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
from core.metrics import get_metrics
from core.watchdog import Watchdog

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

    # Maksimal bir vaqtda asyncio task'lar soni (backpressure).
    # Bu chegaradan oshsa yangi yuzlar yangi task yaratmaydi
    # (drop qilinadi yoki to'g'ridan-to'g'ri navbatga).
    MAX_INFLIGHT_TASKS = 50

    # Shutdown vaqti — bu vaqtdan oshsa thread forced kill.
    SHUTDOWN_TIMEOUT_SEC = 5.0

    def __init__(self, config_path: str = "config.json"):
        """
        Agent komponentlarini ishga tushirish.

        Args:
            config_path: Konfiguratsiya fayli yo'li
        """
        self.logger = get_logger(__name__)
        # threading.Event — atomar, bool ga qaraganda xavfsizroq
        self._stop_event = threading.Event()
        self._main_thread: Optional[threading.Thread] = None

        # Shared async event loop infrastrukturasi
        self._async_loop: Optional[asyncio.AbstractEventLoop] = None
        self._async_thread: Optional[threading.Thread] = None
        self._async_ready = threading.Event()

        # In-flight task semaphore — yuz yuborishlari soni nazorati
        self._inflight_count = 0
        self._inflight_lock = threading.Lock()
        self._dropped_count = 0
        self._submitted_count = 0
        self._completed_count = 0
        self._failed_count = 0
        # Statistika logging davriyligi (sek)
        self._stats_interval = 30.0
        self._stats_thread: Optional[threading.Thread] = None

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

        # Watchdog — RAM/disk monitoring + self-healing
        self.watchdog = Watchdog(
            ram_threshold_percent=80.0,
            disk_threshold_percent=90.0,
            check_interval_sec=10.0,
            on_high_ram=self._on_high_ram,
            on_high_disk=self._on_high_disk,
        )

        # Metrika provider — agentning o'z statistikasi
        get_metrics().register_provider("agent", self.get_stats)
        get_metrics().register_provider("queue", self._queue_stats)

        self.logger.info(f"Agent inicializatsiya tugadi, {len(self.cameras)} ta kamera")

    def _run_async_loop(self) -> None:
        """
        Async event loop thread'i.

        Bu yagona event loop barcha async ishlar uchun:
        - sync_manager.process_face (yuzlarni qayta ishlash)
        - api_client (HTTP yuborish)
        - net_monitor (internet holati)

        Yagona loop = asyncio.run() per face yo'q = 10-100x tez.
        """
        self._async_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._async_loop)
        self._async_ready.set()
        try:
            self._async_loop.run_forever()
        finally:
            try:
                # Qolgan task'larni bekor qilish
                pending = asyncio.all_tasks(self._async_loop)
                for task in pending:
                    task.cancel()
                if pending:
                    self._async_loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
            except Exception as e:
                self.logger.debug(f"Loop tozalashda xato: {e}")
            self._async_loop.close()

    def _submit_async(self, coro) -> bool:
        """
        Async coroutine'ni shared event loop'ga yuborish (backpressure bilan).

        Args:
            coro: Bajarilishi kerak bo'lgan coroutine

        Returns:
            bool: True - submit qilindi, False - drop (backpressure)
        """
        # Backpressure: max in-flight task chegarasi
        with self._inflight_lock:
            if self._inflight_count >= self.MAX_INFLIGHT_TASKS:
                self._dropped_count += 1
                if self._dropped_count % 100 == 1:
                    self.logger.warning(
                        f"Backpressure: in-flight={self._inflight_count}/"
                        f"{self.MAX_INFLIGHT_TASKS}, jami drop={self._dropped_count}"
                    )
                # Coroutine'ni yopish (warning oldini olish)
                coro.close()
                return False
            self._inflight_count += 1

        try:
            future = asyncio.run_coroutine_threadsafe(coro, self._async_loop)
        except RuntimeError:
            # Loop yopilgan
            with self._inflight_lock:
                self._inflight_count -= 1
            coro.close()
            return False

        with self._inflight_lock:
            self._submitted_count += 1

        def _done(_fut: object) -> None:
            with self._inflight_lock:
                self._inflight_count -= 1
                self._completed_count += 1
            try:
                _fut.result()
            except asyncio.CancelledError:
                pass
            except Exception as e:
                with self._inflight_lock:
                    self._failed_count += 1
                self.logger.error(f"Async task xatosi: {e}")

        future.add_done_callback(_done)
        return True

    def get_stats(self) -> Dict[str, int]:
        """
        Joriy backpressure va task statistikasini olish.

        Returns:
            dict: in_flight, submitted, completed, failed, dropped
        """
        with self._inflight_lock:
            return {
                "in_flight": self._inflight_count,
                "submitted": self._submitted_count,
                "completed": self._completed_count,
                "failed": self._failed_count,
                "dropped": self._dropped_count,
                "max_inflight": self.MAX_INFLIGHT_TASKS,
            }

    def _stats_logger_loop(self) -> None:
        """Davriy statistika log (har stats_interval sekundda)."""
        while not self._stop_event.is_set():
            # Tezkor stop — wait timeout bilan
            if self._stop_event.wait(timeout=self._stats_interval):
                break
            stats = self.get_stats()
            # Kameralar statistikasi
            cam_stats = {}
            for cam_id, sampler in self.samplers.items():
                s = sampler.get_stats()
                cam_stats[cam_id] = {
                    "total": s.total_frames,
                    "processed": s.processed_frames,
                    "fps": round(s.current_fps, 1),
                }
            self.logger.info(
                "Statistika | "
                f"in_flight={stats['in_flight']}/{stats['max_inflight']} "
                f"submitted={stats['submitted']} "
                f"completed={stats['completed']} "
                f"failed={stats['failed']} "
                f"dropped={stats['dropped']} "
                f"cameras={cam_stats}"
            )

    def start(self) -> None:
        """Agentni ishga tushirish (barcha komponentlar)."""
        if not self._stop_event.is_set() and self._main_thread is not None:
            self.logger.warning("Agent allaqachon ishlayapti")
            return

        self.logger.info("Agent ishga tushmoqda...")
        self._stop_event.clear()

        # Signal handlerlarni o'rnatish (asosiy thread'da)
        try:
            signal.signal(signal.SIGINT, self._handle_signal)
            signal.signal(signal.SIGTERM, self._handle_signal)
        except ValueError:
            # Asosiy thread'da emas (test/service rejim)
            self.logger.debug("Signal handler o'rnatib bo'lmadi (asosiy thread emas)")

        # YAGONA async event loop'ni alohida thread'da ishga tushirish.
        # Bu eng katta perf yutuq — asyncio.run() per face yo'q.
        self._async_thread = threading.Thread(
            target=self._run_async_loop,
            name="AsyncLoop",
            daemon=True
        )
        self._async_thread.start()

        # Loop tayyor bo'lishini kutish (max 2 sek)
        if not self._async_ready.wait(timeout=2.0):
            raise RuntimeError("Async event loop ishga tushmadi")
        self.logger.info("Async event loop tayyor")

        # Tarmoq monitorini SHARED loop'da ishga tushirish (alohida thread yo'q)
        self.net_monitor.start(loop=self._async_loop)

        # Sinxronlash menejerini ishga tushirish (shared loop ham keladi)
        if hasattr(self.sync_manager, "set_event_loop"):
            self.sync_manager.set_event_loop(self._async_loop)
        self.sync_manager.start()

        # Kameralarni ishga tushirish
        for cam_id, connector in self.cameras.items():
            connector.start()
            self.logger.info(f"Kamera {cam_id} ishga tushdi")

        # Asosiy tsiklni boshlash
        self._main_thread = threading.Thread(
            target=self._main_loop,
            name="MainLoop",
            daemon=False
        )
        self._main_thread.start()

        # Statistika logger thread
        self._stats_thread = threading.Thread(
            target=self._stats_logger_loop,
            name="StatsLogger",
            daemon=True
        )
        self._stats_thread.start()

        # Watchdog (RAM/disk monitoring)
        self.watchdog.start()

        self.logger.info("Agent to'liq ishga tushdi")

        # Blocking — stop_event ni kutish (signal yoki KeyboardInterrupt)
        try:
            while not self._stop_event.is_set():
                self._stop_event.wait(timeout=1.0)
                # Agar main thread o'lik bo'lsa, chiqamiz
                if self._main_thread and not self._main_thread.is_alive():
                    self.logger.warning("Main loop kutilmaganda to'xtadi")
                    break
        except KeyboardInterrupt:
            self.logger.info("Keyboard interrupt qabul qilindi")
        finally:
            self.stop()

    def stop(self) -> None:
        """Agentni to'xtatish (graceful shutdown)."""
        if self._stop_event.is_set() and self._main_thread is None:
            return

        self.logger.info("Agent to'xtatilmoqda...")
        self._stop_event.set()

        # Watchdog to'xtatish
        try:
            self.watchdog.stop()
        except Exception as e:
            self.logger.error(f"Watchdog stop xatosi: {e}")

        # Kameralarni to'xtatish (RTSP socket release)
        for cam_id, connector in self.cameras.items():
            try:
                connector.stop()
                self.logger.info(f"Kamera {cam_id} to'xtatildi")
            except Exception as e:
                self.logger.error(f"Kamera {cam_id} to'xtatish xatosi: {e}")

        # Asosiy thread ni kutish (max SHUTDOWN_TIMEOUT)
        if self._main_thread and self._main_thread.is_alive():
            self._main_thread.join(timeout=self.SHUTDOWN_TIMEOUT_SEC)
            if self._main_thread.is_alive():
                self.logger.warning("Main thread shutdown timeout!")

        # Sinxronlash va tarmoq monitorini to'xtatish
        try:
            self.sync_manager.stop()
        except Exception as e:
            self.logger.error(f"sync_manager.stop xatosi: {e}")

        try:
            self.net_monitor.stop()
        except Exception as e:
            self.logger.error(f"net_monitor.stop xatosi: {e}")

        # API klientini yopish — SHARED event loop'da
        # (asyncio.run() per close YO'Q endi)
        if self._async_loop and not self._async_loop.is_closed():
            try:
                close_future = asyncio.run_coroutine_threadsafe(
                    self.api_client.close(),
                    self._async_loop
                )
                close_future.result(timeout=3.0)
            except Exception as e:
                self.logger.error(f"API client yopish xatosi: {e}")

            # Event loop'ni to'xtatish
            self._async_loop.call_soon_threadsafe(self._async_loop.stop)

        # Async thread'ni kutish
        if self._async_thread and self._async_thread.is_alive():
            self._async_thread.join(timeout=2.0)

        # Bazalarni yopish
        try:
            self.local_db.close()
        except Exception as e:
            self.logger.error(f"local_db yopish xatosi: {e}")

        try:
            self.queue.cleanup()
            self.queue.close()
        except Exception as e:
            self.logger.error(f"queue yopish xatosi: {e}")

        if self._dropped_count > 0:
            self.logger.info(
                f"Jami {self._dropped_count} ta yuz backpressure tufayli drop qilindi"
            )

        self.logger.info("Agent to'xtatildi")

    def _main_loop(self) -> None:
        """Asosiy ish tsikli - kadrlarni qayta ishlash."""
        self.logger.info("Asosiy tsikl boshlandi")

        while not self._stop_event.is_set():
            any_frame_processed = False

            for cam_id, connector in self.cameras.items():
                if self._stop_event.is_set():
                    break

                if not connector.is_connected:
                    continue

                # Kadr olish (qisqa timeout — fairness multi-cam uchun)
                frame_data = connector.get_frame(timeout=0.05)
                if frame_data is None:
                    continue

                # FPS bo'yicha tanlash
                sampler = self.samplers.get(cam_id)
                if sampler and not sampler.should_process(frame_data.frame):
                    continue

                # Kadrni qayta ishlash
                any_frame_processed = True
                try:
                    self._process_frame(cam_id, frame_data.frame)
                except Exception as e:
                    self.logger.error(f"Kadr qayta ishlash xatosi: {e}")

            # Agar hech bir kameradan kadr olinmasa, biroz dam olamiz
            # (CPU busy-wait oldini olish)
            if not any_frame_processed:
                self._stop_event.wait(timeout=0.02)

        self.logger.info("Asosiy tsikl tugadi")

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

            # Online/Offline rejimga qarab qayta ishlash —
            # SHARED async loop'ga submit (fire-and-forget + backpressure).
            # Bu yerda asyncio.run() YO'Q — eng katta perf yutuq.
            self._submit_async(
                self.sync_manager.process_face(
                    crop_result.jpeg_data,
                    metadata
                )
            )

    def _handle_signal(self, signum: int, frame) -> None:
        """OS signallarini qabul qilish (SIGTERM, SIGINT)."""
        self.logger.info(f"Signal qabul qilindi: {signum}")
        self.stop()

    # ============================================================
    # Watchdog callbacks
    # ============================================================

    def _on_high_ram(self, ram_percent: float) -> None:
        """RAM kritik — backpressure kuchaytirish."""
        # MAX_INFLIGHT ni vaqtincha pasaytirish
        old = self.MAX_INFLIGHT_TASKS
        new = max(10, old // 2)
        if new != old:
            self.MAX_INFLIGHT_TASKS = new
            self.logger.warning(
                f"RAM bosimi tufayli backpressure kuchaytirildi: "
                f"max_inflight {old} -> {new}"
            )

    def _on_high_disk(self, disk_percent: float) -> None:
        """Disk to'la — eski navbat yozuvlarini majburiy tozalash."""
        try:
            self.logger.warning("Disk to'la — majburiy queue cleanup")
            self.queue.cleanup()
        except Exception as e:
            self.logger.error(f"Majburiy cleanup xatosi: {e}")

    def _queue_stats(self) -> Dict[str, int]:
        """Queue statistika metrika provider'i."""
        try:
            stats = self.queue.get_stats()
            # Faqat int/str maydonlar
            return {
                k: v for k, v in stats.items()
                if isinstance(v, (int, float, str, bool))
            }
        except Exception as e:
            return {"error": str(e)}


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
