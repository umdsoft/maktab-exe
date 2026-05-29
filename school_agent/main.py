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
Version: __init__.py: __version__ (yagona manba) — _get_version() ga qarang
"""

import argparse
import asyncio
import signal
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path

import cv2

# OpenCV ichki thread pulini cheklash — Python GIL bilan kurashmasin.
# Bir thread, lekin SIMD optimallashtirish saqlanadi.
# Multi-camera holatda CPU% sezilarli pasayadi.
cv2.setNumThreads(1)
cv2.setUseOptimized(True)

# Modul importlari
from camera.connector import CameraConnector
from camera.frame_sampler import FrameSampler
from config.config_manager import ConfigManager
from core.detector_pool import DetectorPool
from core.metrics import get_metrics
from core.pipeline import MultiCameraPipeline
from core.watchdog import TaskSupervisor, Watchdog
from detection.cropper import FaceCropper
from detection.face_detector import FaceDetector
from detection.quality_filter import QualityFilter
from face_queue.local_queue import LocalQueue
from network.api_client import APIClient
from network.net_monitor import NetworkMonitor
from network.sync_manager import SyncManager
from recognition.local_db import LocalDatabase
from recognition.offline_sface import OfflineSFace
from utils.logger import get_logger, setup_logger

# Opsional importlar
try:
    from updater.auto_updater import AutoUpdater
except ImportError:
    AutoUpdater = None

try:
    from tray.tray_app import TrayApp
except ImportError:
    TrayApp = None


def _get_version() -> str:
    """
    Agent versiyasini YAGONA manbadan (__init__.py: __version__) o'qish.

    Package rejim (`from school_agent import ...`) va script rejim
    (main.py to'g'ridan ishga tushirilgan) — ikkalasini ham qo'llab-quvvatlaydi.
    Hardcoded versiyalar (oldin tray="2.3.0", diagnostics="2.1.0") o'rniga.
    """
    try:
        from school_agent import __version__ as _ver
        return _ver
    except ImportError:
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "_agent_init", Path(__file__).parent / "__init__.py"
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod.__version__
        except Exception:
            return "unknown"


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
        self._running = False  # Aniq start guard (atomik bool emas, Lock kerak)
        self._lifecycle_lock = threading.Lock()  # start/stop atomar
        self._main_thread: threading.Thread | None = None

        # Shared async event loop infrastrukturasi
        self._async_loop: asyncio.AbstractEventLoop | None = None
        self._async_thread: threading.Thread | None = None
        self._async_ready = threading.Event()

        # In-flight task semaphore — yuz yuborishlari soni nazorati
        self._inflight_count = 0
        self._inflight_lock = threading.Lock()
        self._dropped_count = 0

        # D2 — Frame hash skip cache (per-camera)
        # {camera_id: (hash, timestamp, cached_faces)}
        self._frame_hash_cache: Dict[str, tuple] = {}
        self._FRAME_HASH_TTL_SEC = 0.1  # 100ms — static frame'lar uchun OK
        self._submitted_count = 0
        self._completed_count = 0
        self._failed_count = 0
        # Statistika logging davriyligi (sek)
        self._stats_interval = 30.0
        self._stats_thread: threading.Thread | None = None

        # Konfiguratsiya
        self.config = ConfigManager(config_path)
        self.config.load()
        self.logger.info(f"Konfiguratsiya yuklandi: {self.config.school_code}")

        # Model yo'llari
        base_path = Path(__file__).parent
        yunet_path = base_path / "assets" / "models" / "face_detection_yunet_2023mar.onnx"
        sface_path = base_path / "assets" / "models" / "face_recognition_sface_2021dec.onnx"

        # SHARED ONNX executor — face_detector + offline_sface bitta
        # thread'da seriallashtiriladi (2 alohida thread o'rniga 1 ta).
        # CPU resurslar tejaladi, kontekst almashish kamayadi.
        self._onnx_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="onnx-shared"
        )

        # Yuz topuvchi (YuNet)
        self.detector = FaceDetector(str(yunet_path), executor=self._onnx_executor)
        self.logger.info("YuNet model yuklandi")

        # Sifat filtri
        self.quality_filter = QualityFilter(self.config.quality)

        # Yuz kesuvchi
        self.cropper = FaceCropper(self.config.school_code)

        # Offline tanuvchi (SFace) — shared executor
        self.offline_recognizer = OfflineSFace(
            str(sface_path),
            self.config.offline.match_threshold,
            executor=self._onnx_executor,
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

        # A1 — ConsentManager (sync_manager process_face'da consent check)
        # Bir DB faylda saqlanadi
        try:
            from school.consent_manager import ConsentManager
            self.consent_manager = ConsentManager(str(data_path / "consents.db"))
        except Exception as e:
            self.logger.warning("ConsentManager init xatosi: %s", e)
            self.consent_manager = None

        # Jonli davomat (keldi-ketdi) — agent tanilgan person_id ni
        # school.db'ga yozadi; web UI (run_app.py) shu faylni o'qib jonli
        # ko'rsatadi. Bir fayl, WAL rejimi → multi-process xavfsiz.
        try:
            from school.school_repository import SchoolRepository
            self.school_repo = SchoolRepository(str(data_path / "school.db"))
            self.logger.info("SchoolRepository ulandi (jonli davomat)")
        except Exception as e:
            self.logger.warning("SchoolRepository init xatosi: %s", e)
            self.school_repo = None

        # Sinxronlash menejeri (consent_manager + school_code + school_repo)
        self.sync_manager = SyncManager(
            self.api_client,
            self.net_monitor,
            self.queue,
            self.offline_recognizer,
            self.local_db,
            consent_manager=self.consent_manager,
            school_code=self.config.school_code,
            school_repo=self.school_repo,
        )

        # Kamera konektorlari
        self.cameras: dict[str, CameraConnector] = {}
        self.samplers: dict[str, FrameSampler] = {}

        # S3.W14 — Camera state callback metrika'ga
        # Holat o'zgargan har gal: metrika counter + audit log + log
        self._camera_states: Dict[str, str] = {}
        for cam_config in self.config.cameras:
            connector = CameraConnector(cam_config)
            sampler = FrameSampler(self.config.sampling)
            cam_id = cam_config.id

            # State callback — closure cam_id'ni capture qiladi
            def _make_callback(cid: str):
                def _on_state(state):
                    state_str = state.value if hasattr(state, "value") else str(state)
                    old = self._camera_states.get(cid, "unknown")
                    self._camera_states[cid] = state_str
                    if old != state_str:
                        get_metrics().increment(f"camera_state_change_{cid}")
                        self.logger.info(
                            "Camera %s holati: %s -> %s", cid, old, state_str
                        )
                return _on_state

            connector.on_state_change(_make_callback(cam_id))
            self.cameras[cam_id] = connector
            self.samplers[cam_id] = sampler

        # Metrika provider — kameralar holati
        get_metrics().register_provider(
            "camera_states", lambda: dict(self._camera_states)
        )

        # Tray icon status indikator (kompyuter foydalanuvchi sifatida ko'rinadi)
        # Service rejim'da tray ishlamaydi (no session) — script rejimda foydali
        if TrayApp is not None:
            try:
                self.tray = TrayApp(
                    school_code=self.config.school_code,
                    version=_get_version(),
                    data_dir=str(data_path),
                )
                self.logger.info("Tray icon inicializatsiya qilindi")
            except Exception as e:
                self.logger.debug("Tray icon yo'q (service rejim?): %s", e)
                self.tray = None
        else:
            self.tray = None

        # S2.W9 — AutoUpdater integration (oldin: self.updater = None)
        # Updater scheduled task: har 6 soatda yangilanish tekshirish
        if AutoUpdater is not None:
            try:
                # Versiyani YAGONA manbadan (__init__.py) o'qish
                _ver = _get_version()
                self.updater = AutoUpdater(
                    api_client=self.api_client,
                    current_version=_ver,
                )
                self.logger.info("AutoUpdater inicializatsiya qilindi (v%s)", _ver)
            except Exception as e:
                self.logger.warning("AutoUpdater init xatosi: %s", e)
                self.updater = None
        else:
            self.updater = None

        # Runtime config — kuchsiz HW uchun moslashtirish
        rt = self.config.runtime
        # Config'dan dinamik qiymatlar (instance attribute — class const shadow)
        self.MAX_INFLIGHT_TASKS = rt.max_inflight_tasks
        self.SHUTDOWN_TIMEOUT_SEC = rt.shutdown_timeout_sec

        # DetectorPool — N ta parallel ONNX (10-12 kamera uchun)
        # 1 ta kamera bo'lsa pool ishlatilmaydi (legacy main_loop tezroq)
        self.detector_pool: DetectorPool | None = None
        self.pipeline: MultiCameraPipeline | None = None
        self._use_pipeline = (
            rt.pipeline_enabled and len(self.config.cameras) >= 2
        )
        if self._use_pipeline:
            self.detector_pool = DetectorPool(
                model_path=str(yunet_path),
                pool_size=rt.detector_pool_size,
                max_queue_size=100,
                max_inference_dim=640,
            )
            self.logger.info(
                "Multi-camera pipeline yoqilgan (kamera=%d, pool=%d)",
                len(self.config.cameras),
                self.detector_pool.pool_size,
            )
            # Metrika provider
            get_metrics().register_provider(
                "detector_pool", self.detector_pool.get_metrics
            )

        # Watchdog — RAM/disk monitoring + self-healing
        self.watchdog = Watchdog(
            ram_threshold_percent=rt.watchdog_ram_threshold,
            disk_threshold_percent=rt.watchdog_disk_threshold,
            check_interval_sec=rt.watchdog_check_interval_sec,
            on_high_ram=self._on_high_ram,
            on_high_disk=self._on_high_disk,
        )

        # TaskSupervisor — kritik thread'larni qayta tiklash (self-healing)
        self.supervisor = TaskSupervisor(max_restarts=3, restart_window_sec=60)

        # Metrika provider — agentning o'z statistikasi
        get_metrics().register_provider("agent", self.get_stats)
        get_metrics().register_provider("queue", self._queue_stats)

        # Hot-reload callbacks — config o'zgarsa quyidagi komponentlar
        # avtomatik yangilanadi (markaziy server config push qilganda)
        self.config.on_reload(self._reload_components)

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

    def get_stats(self) -> dict[str, int]:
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

    def _config_watcher_loop(self) -> None:
        """
        C3 — config.json fayl o'zgarishi monitor (mtime polling).

        `watchdog` paketi yo'q (vendor lock yo'q) — oddiy mtime
        polling har 10 sek. Fayl o'zgarsa, config.reload() chaqirilib,
        callback'lar orqali komponentlar yangilanadi.
        """
        cfg_path = self.config.config_path
        if not cfg_path.exists():
            self.logger.debug("Config watcher: fayl topilmadi (%s)", cfg_path)
            return
        try:
            last_mtime = cfg_path.stat().st_mtime
        except Exception:
            last_mtime = 0
        while not self._stop_event.is_set():
            try:
                if cfg_path.exists():
                    cur_mtime = cfg_path.stat().st_mtime
                    if cur_mtime != last_mtime and cur_mtime > 0:
                        self.logger.info("Config fayl o'zgardi — reload")
                        try:
                            self.config.reload()
                        except Exception as e:
                            self.logger.error("Config reload xatosi: %s", e)
                        last_mtime = cur_mtime
            except Exception as e:
                self.logger.debug("Config watcher tick xatosi: %s", e)
            self._stop_event.wait(timeout=10.0)

    def _backup_scheduler_loop(self) -> None:
        """
        C1 — Haftalik backup scheduler (yakshanba 02:00).

        Avtomatik backup ZIP yaratadi, oxirgi 4 ta backup saqlaydi
        (eskirgaranlar o'chiriladi — disk to'lib qolmasligi uchun).
        """
        import datetime as _dt
        from utils.backup_manager import BackupManager
        backup_mgr = BackupManager(Path(__file__).parent / "data")
        last_backup_date = None
        while not self._stop_event.is_set():
            try:
                now = _dt.datetime.now()
                # Yakshanba (weekday=6) va 02:00-03:00 oralig'i, kuniga 1 marta
                if (
                    now.weekday() == 6
                    and 2 <= now.hour < 3
                    and last_backup_date != now.date()
                ):
                    self.logger.info("Haftalik backup scheduler ishga tushdi")
                    backup_dir = Path(__file__).parent / "data" / "backups"
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    ts = now.strftime("%Y%m%d_%H%M%S")
                    sc = self.config.school_code or "UNKNOWN"
                    backup_path = backup_dir / f"backup_{sc}_{ts}.zip"
                    result = backup_mgr.create_backup(backup_path, sc)
                    if result.get("success"):
                        self.logger.info(
                            "Haftalik backup yaratildi: %s (%d fayl, %.1f MB)",
                            backup_path.name, result["file_count"],
                            result["total_bytes"] / 1024 / 1024
                        )
                        # Eski backup'larni tozalash (max 4 ta saqlash)
                        old_backups = sorted(backup_dir.glob("backup_*.zip"))
                        for old in old_backups[:-4]:
                            try:
                                old.unlink()
                                self.logger.info("Eski backup o'chirildi: %s", old.name)
                            except Exception:
                                pass
                    else:
                        self.logger.error("Backup xatosi: %s", result.get("error"))
                    last_backup_date = now.date()
            except Exception as e:
                self.logger.debug("Backup scheduler tick xatosi: %s", e)
            # Har 30 daqiqa tekshirish
            self._stop_event.wait(timeout=1800)

    def _key_rotation_scheduler_loop(self) -> None:
        """
        C2 — Yillik kalit rotatsiya scheduler.

        Har yili 1-yanvar 03:00 da DPAPI kalit rotatsiya qilinadi.
        MultiFernet eski kalit'lar bilan dekript'ni davom ettiradi.
        """
        import datetime as _dt
        from utils.crypto import CryptoManager
        last_rotation_year = None
        crypto = CryptoManager()
        while not self._stop_event.is_set():
            try:
                now = _dt.datetime.now()
                if (
                    now.month == 1
                    and now.day == 1
                    and 3 <= now.hour < 4
                    and last_rotation_year != now.year
                ):
                    self.logger.info("Yillik kalit rotatsiya scheduler")
                    ok = crypto.rotate_key()
                    if ok:
                        self.logger.info("Kalit rotatsiya muvaffaqiyatli (%d-yil)", now.year)
                    last_rotation_year = now.year
            except Exception as e:
                self.logger.debug("Key rotation tick xatosi: %s", e)
            # Har 1 soat tekshirish (yiliga 1 marta — past frequency)
            self._stop_event.wait(timeout=3600)

    def _updater_check_loop(self) -> None:
        """
        S2.W9 — Auto-update scheduler (har 6 soat).

        Yangi versiya bo'lsa: queue drain → download → verify → apply.
        Apply muvaffaqiyatli bo'lsa, agent restart kerak (service).
        """
        if self.updater is None:
            return
        check_interval = 6 * 3600  # 6 soat
        while not self._stop_event.is_set():
            if self._stop_event.wait(timeout=check_interval):
                break
            try:
                # Async chaqiruv — shared loop'da
                if self._async_loop and not self._async_loop.is_closed():
                    fut = asyncio.run_coroutine_threadsafe(
                        self._check_and_apply_update(),
                        self._async_loop,
                    )
                    try:
                        fut.result(timeout=600)  # 10 daq update uchun
                    except FutureTimeoutError:
                        self.logger.warning("Update check timeout")
            except Exception as e:
                self.logger.error("Update scheduler xatosi: %s", e)

    async def _check_and_apply_update(self) -> None:
        """Check yangilanishni va apply (queue drain + A3 self-restart)."""
        try:
            info = await self.updater.check_for_updates()
            if info is None:
                return
            self.logger.info("Yangi versiya topildi: %s", info.version)
            ok = await self.updater.apply_update(queue=self.queue)
            if ok:
                self.logger.info(
                    "Update muvaffaqiyatli (%s) — agent restart qilinadi", info.version
                )
                # A3 — self-restart (service yoki script)
                # Avval graceful stop, keyin restart trigger
                try:
                    self.stop()
                except Exception as e:
                    self.logger.error("Pre-restart stop xatosi: %s", e)
                # NB: trigger_self_restart os.execv chaqirsa, bu nuqtadan
                # keyin kod ishlamaydi
                self.updater.trigger_self_restart()
        except Exception as e:
            self.logger.error("Update check/apply xatosi: %s", e)

    def _vacuum_scheduler_loop(self) -> None:
        """
        Tunda (00:00-04:00 oralig'ida) VACUUM va cleanup ishga tushadi.

        Har soatda tekshiramiz — agar tun bo'lsa va bugun hali bajarilmagan
        bo'lsa, queue + local_db VACUUM ishga tushadi.
        """
        import datetime as _dt
        last_vacuum_date = None
        while not self._stop_event.is_set():
            try:
                now = _dt.datetime.now()
                hour = now.hour
                today = now.date()
                # Tun (00:00-04:00) va bugun hali bajarilmagan
                if 0 <= hour < 4 and last_vacuum_date != today:
                    self.logger.info("Tunda VACUUM scheduler ishga tushdi")
                    try:
                        self.queue.cleanup()  # JPEG wipe + DELETE
                        # vacuum cleanup ichida chaqiriladi
                        self.logger.info("VACUUM tugadi")
                    except Exception as e:
                        self.logger.error(f"VACUUM xatosi: {e}")
                    last_vacuum_date = today
            except Exception as e:
                self.logger.debug(f"Vacuum scheduler tick xatosi: {e}")
            # Har 30 daqiqa tekshirish
            self._stop_event.wait(timeout=1800)

    def _stats_logger_loop(self) -> None:
        """Davriy statistika log (har stats_interval sekundda)."""
        while not self._stop_event.is_set():
            # Tezkor stop — wait timeout bilan
            if self._stop_event.wait(timeout=self._stats_interval):
                break
            stats = self.get_stats()
            # Kameralar statistikasi
            cam_stats = {}
            cams_online = 0
            for cam_id, sampler in self.samplers.items():
                s = sampler.get_stats()
                cam_stats[cam_id] = {
                    "total": s.total_frames,
                    "processed": s.processed_frames,
                    "fps": round(s.current_fps, 1),
                }
                connector = self.cameras.get(cam_id)
                if connector and connector.is_connected:
                    cams_online += 1
            self.logger.info(
                "Statistika | in_flight=%d/%d submitted=%d completed=%d "
                "failed=%d dropped=%d cameras=%s",
                stats['in_flight'], stats['max_inflight'],
                stats['submitted'], stats['completed'],
                stats['failed'], stats['dropped'], cam_stats
            )

            # Tray status yangilash (script rejimda foydali)
            if self.tray is not None:
                try:
                    from tray.tray_app import TrayStatus
                    queue_pending = self.queue.pending_count
                    is_online = self.net_monitor.is_online
                    # Status aniqlash
                    if cams_online == 0 and len(self.cameras) > 0:
                        status = TrayStatus.ERROR
                    elif is_online:
                        status = TrayStatus.ONLINE
                    else:
                        status = TrayStatus.OFFLINE
                    self.tray.set_status(status)
                    self.tray.set_queue_size(queue_pending)
                    self.tray.set_cameras(cams_online, len(self.cameras))
                except Exception as e:
                    self.logger.debug("Tray update xatosi: %s", e)

    def start(self) -> None:
        """Agentni ishga tushirish (barcha komponentlar)."""
        with self._lifecycle_lock:
            if self._running:
                self.logger.warning("Agent allaqachon ishlayapti")
                return
            self._running = True

        self.logger.info("Agent ishga tushmoqda...")
        self._stop_event.clear()

        # Signal handlerlarni o'rnatish (asosiy thread'da)
        try:
            signal.signal(signal.SIGINT, self._handle_signal)
            signal.signal(signal.SIGTERM, self._handle_signal)
            # S2.W10 — SIGHUP (Unix) / SIGBREAK (Windows) — config reload
            # Windows'da SIGBREAK = Ctrl+Break
            try:
                if hasattr(signal, "SIGHUP"):
                    signal.signal(signal.SIGHUP, self._handle_reload_signal)
                elif hasattr(signal, "SIGBREAK"):
                    signal.signal(signal.SIGBREAK, self._handle_reload_signal)
            except (ValueError, OSError) as e:
                self.logger.debug("Reload signal handler o'rnatilmadi: %s", e)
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
            self.logger.info("Kamera %s ishga tushdi", cam_id)

        # MULTI-CAMERA PIPELINE (v2.4) — 10-12 kamera parallel non-blocking
        if self._use_pipeline and self.detector_pool is not None:
            self.logger.info("Pipeline rejim: parallel multi-camera workers")
            # Pool init
            self.detector_pool.start()
            # Pipeline init
            self.pipeline = MultiCameraPipeline(
                detector_pool=self.detector_pool,
                quality_filter=self.quality_filter,
                cropper=self.cropper,
                on_face_ready=self._on_face_ready,
                capture_queue_size=self.config.runtime.capture_queue_size,
            )
            # Pipeline start (async — shared loop'da)
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    self.pipeline.start(self.cameras, self.samplers),
                    self._async_loop,
                )
                fut.result(timeout=10.0)
            except Exception as e:
                self.logger.error("Pipeline start xatosi: %s", e)
                self._use_pipeline = False  # Fallback legacy

            # Pipeline metrika
            get_metrics().register_provider(
                "pipeline", self.pipeline.get_metrics
            )

        # LEGACY main loop (1 kamera yoki pipeline fallback)
        if not self._use_pipeline:
            self.logger.info("Legacy main_loop rejim (kamera kam)")
            self._main_thread = self.supervisor.supervise(
                "main_loop",
                self._main_loop_safe,
                restart_delay=2.0,
            )

        # Statistika logger thread
        self._stats_thread = threading.Thread(
            target=self._stats_logger_loop,
            name="StatsLogger",
            daemon=True
        )
        self._stats_thread.start()

        # Vacuum scheduler (tunda 00:00-04:00)
        self._vacuum_thread = threading.Thread(
            target=self._vacuum_scheduler_loop,
            name="VacuumScheduler",
            daemon=True
        )
        self._vacuum_thread.start()

        # C1 — Backup scheduler (yakshanba 02:00)
        self._backup_thread = threading.Thread(
            target=self._backup_scheduler_loop,
            name="BackupScheduler",
            daemon=True
        )
        self._backup_thread.start()

        # C3 — Config file watcher (mtime polling, 10s)
        self._config_watcher_thread = threading.Thread(
            target=self._config_watcher_loop,
            name="ConfigWatcher",
            daemon=True
        )
        self._config_watcher_thread.start()

        # C2 — Key rotation scheduler (yiliga 1-yanvar 03:00)
        self._key_rotation_thread = threading.Thread(
            target=self._key_rotation_scheduler_loop,
            name="KeyRotationScheduler",
            daemon=True
        )
        self._key_rotation_thread.start()

        # S2.W9 — AutoUpdater scheduler (har 6 soat)
        if self.updater is not None:
            self._updater_thread = threading.Thread(
                target=self._updater_check_loop,
                name="UpdateScheduler",
                daemon=True
            )
            self._updater_thread.start()

        # Watchdog (RAM/disk monitoring)
        self.watchdog.start()

        # Tray icon (script rejimda — service rejimda no session/desktop)
        if self.tray is not None:
            try:
                self.tray.start()
                self.logger.info("Tray icon ishga tushdi")
            except Exception as e:
                self.logger.debug("Tray start xatosi (service rejim?): %s", e)
                self.tray = None

        self.logger.info("Agent to'liq ishga tushdi")

        # Blocking — stop_event ni kutish (signal yoki KeyboardInterrupt)
        try:
            while not self._stop_event.is_set():
                self._stop_event.wait(timeout=1.0)
        except KeyboardInterrupt:
            self.logger.info("Keyboard interrupt qabul qilindi")
        finally:
            self.stop()

    def stop(self) -> None:
        """Agentni to'xtatish (graceful shutdown)."""
        with self._lifecycle_lock:
            if not self._running:
                return
            self._running = False

        self.logger.info("Agent to'xtatilmoqda...")
        self._stop_event.set()

        # Pipeline to'xtatish (v2.4 multi-camera)
        if self.pipeline is not None and self._async_loop and not self._async_loop.is_closed():
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    self.pipeline.stop(),
                    self._async_loop,
                )
                fut.result(timeout=5.0)
            except Exception as e:
                self.logger.error("Pipeline stop xatosi: %s", e)

        # Detector pool to'xtatish
        if self.detector_pool is not None:
            try:
                self.detector_pool.stop()
            except Exception as e:
                self.logger.error("DetectorPool stop xatosi: %s", e)

        # Watchdog to'xtatish
        try:
            self.watchdog.stop()
        except Exception as e:
            self.logger.error("Watchdog stop xatosi: %s", e)

        # Kameralarni to'xtatish (RTSP socket release)
        for cam_id, connector in self.cameras.items():
            try:
                connector.stop()
                self.logger.info(f"Kamera {cam_id} to'xtatildi")
            except Exception as e:
                self.logger.error(f"Kamera {cam_id} to'xtatish xatosi: {e}")

        # Supervisor — barcha supervised thread'larni graceful to'xtatish
        # (bu yerda main_loop ham join qilinadi)
        try:
            self.supervisor.stop(timeout=self.SHUTDOWN_TIMEOUT_SEC)
        except Exception as e:
            self.logger.error("Supervisor stop xatosi: %s", e)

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

        # ONNX detector/recognizer close — shared executor bo'lsa
        # ular o'zlarining executor'ni yopmaydi
        try:
            self.detector.close()
        except Exception as e:
            self.logger.error("detector close xatosi: %s", e)
        try:
            self.offline_recognizer.close()
        except Exception as e:
            self.logger.error("recognizer close xatosi: %s", e)

        # Shared ONNX executor — agent o'zi yopadi
        try:
            self._onnx_executor.shutdown(wait=True, cancel_futures=False)
        except Exception as e:
            self.logger.error("ONNX executor close xatosi: %s", e)

        # Bazalarni yopish
        try:
            self.local_db.close()
        except Exception as e:
            self.logger.error(f"local_db yopish xatosi: {e}")

        try:
            if self.school_repo is not None:
                self.school_repo.close()
        except Exception as e:
            self.logger.error(f"school_repo yopish xatosi: {e}")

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

    async def _on_face_ready(self, jpeg_data: bytes, metadata: dict) -> None:
        """
        Pipeline callback: sifatli yuz tayyor bo'ldi → sync_manager'ga.

        Bu metod async (shared loop'da). Backpressure semaphore'ni
        ham hisobga oladi.
        """
        # Inline backpressure (semaphore tekshiruvi)
        with self._inflight_lock:
            if self._inflight_count >= self.MAX_INFLIGHT_TASKS:
                self._dropped_count += 1
                if self._dropped_count % 100 == 1:
                    self.logger.warning(
                        "Backpressure (pipeline): in_flight=%d/%d, dropped=%d",
                        self._inflight_count, self.MAX_INFLIGHT_TASKS,
                        self._dropped_count
                    )
                return
            self._inflight_count += 1
            self._submitted_count += 1

        try:
            await self.sync_manager.process_face(jpeg_data, metadata)
            with self._inflight_lock:
                self._completed_count += 1
        except Exception as e:
            with self._inflight_lock:
                self._failed_count += 1
            self.logger.error("Pipeline process_face xato: %s", e)
        finally:
            with self._inflight_lock:
                self._inflight_count -= 1

    def _main_loop_safe(self) -> None:
        """
        Asosiy loop wrapper — supervisor uchun. Stop_event qaytaradi.

        Agar bu funksiya exception otsa, supervisor uni 2 sek dan keyin
        qayta ishga tushiradi (max 3 marta).
        """
        self._main_loop()

    def _main_loop(self) -> None:
        """
        Asosiy ish tsikli - kadrlarni qayta ishlash.

        Multi-camera fairness:
            - Har iteratsiyada kameralar tartibi rotatsiya qilinadi
              (round-robin) — har safar boshqa kamera birinchi ishlanadi.
            - Har kamera uchun MAX 1 ta kadr qayta ishlanadi (loop dan o'tib),
              keyin keyingisiga. Shu bilan bir kamera 10 ta yuz topgan bo'lsa,
              boshqa kameralar starve etmaydi.
        """
        self.logger.info("Asosiy tsikl boshlandi")
        rotation_offset = 0  # Round-robin uchun

        while not self._stop_event.is_set():
            any_frame_processed = False

            # Round-robin tartibi — har iteratsiyada birinchi kamera o'zgaradi
            cam_ids = list(self.cameras.keys())
            if not cam_ids:
                self._stop_event.wait(timeout=0.5)
                continue
            n = len(cam_ids)
            # Rotated order: offset dan boshlab tsiklik
            ordered_cams = [cam_ids[(rotation_offset + i) % n] for i in range(n)]
            rotation_offset = (rotation_offset + 1) % n

            for cam_id in ordered_cams:
                if self._stop_event.is_set():
                    break

                connector = self.cameras[cam_id]
                if not connector.is_connected:
                    continue

                # Kadr olish — non-blocking (poll). Boshqa kameralar kutmasin.
                frame_data = connector.get_frame(timeout=0.0)
                if frame_data is None:
                    continue

                # FPS bo'yicha tanlash
                sampler = self.samplers.get(cam_id)
                if sampler and not sampler.should_process(frame_data.frame):
                    continue

                # Kadrni qayta ishlash (HAR kamera dan FAQAT 1 ta kadr)
                # — fairness: yuzlar ko'p bo'lgan kamera boshqalarni starve etmasin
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

        D2 — Frame hash skip: agar kadr hash oldingisi bilan bir xil va
        TTL ichida (100ms), ONNX chaqirilmaydi — oxirgi natija ishlatiladi.
        Static sinflar uchun 50-70% ONNX call tejaydi.

        Args:
            camera_id: Kamera identifikatori
            frame: OpenCV kadr (numpy array)
        """
        # D2 — Frame hash skip (per-camera)
        import time as _t
        try:
            import hashlib
            small = cv2.resize(frame, (32, 32), interpolation=cv2.INTER_AREA)
            frame_hash = hashlib.blake2b(small.tobytes(), digest_size=6).hexdigest()
        except Exception:
            frame_hash = None

        now = _t.time()
        cache_entry = self._frame_hash_cache.get(camera_id)
        if (
            frame_hash is not None
            and cache_entry is not None
            and cache_entry[0] == frame_hash
            and now - cache_entry[1] < self._FRAME_HASH_TTL_SEC
        ):
            # Bir xil kadr — cached faces ishlatiladi (ONNX skip)
            faces = cache_entry[2]
            get_metrics().increment("detect_hash_skip")
        else:
            # ONNX detect async loop'da bajariladi (dedicated thread)
            try:
                future = asyncio.run_coroutine_threadsafe(
                    self.detector.detect_async(frame),
                    self._async_loop,
                )
                faces = future.result(timeout=2.0)
            except (TimeoutError, FutureTimeoutError):
                self.logger.warning("Kamera %s: detect timeout", camera_id)
                return
            except Exception as e:
                self.logger.error("Detect xatosi: %s", e)
                return
            # Cache yangilash
            if frame_hash is not None:
                self._frame_hash_cache[camera_id] = (frame_hash, now, faces)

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
        self.logger.info("Signal qabul qilindi: %d", signum)
        self.stop()

    def _handle_reload_signal(self, signum: int, frame) -> None:
        """
        S2.W10 — SIGHUP/SIGBREAK signal: config reload.

        Usage:
            kill -HUP <pid>          # Unix
            (Ctrl+Break boot'da)     # Windows console
        """
        self.logger.info("Reload signal qabul qilindi (%d), config qayta yuklanmoqda...", signum)
        try:
            ok = self.config.reload()
            self.logger.info("Config reload: %s", "muvaffaqiyatli" if ok else "muvaffaqiyatsiz")
        except Exception as e:
            self.logger.error("Config reload xatosi: %s", e)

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

    def _reload_components(self, _config) -> None:
        """
        Config qayta yuklanganda chaqiriladi (hot-reload).

        Yangilanadigan komponentlar:
            - Sampling FPS va quality threshold
            - Queue retention parametrlar
            - Offline match threshold

        Eslatma: Kameralar yoki server URL o'zgarsa, agent restart kerak
        (RTSP ulanish va API klient qayta yaratilishi kerak).
        """
        self.logger.info("Config qayta yuklandi, komponentlar yangilanmoqda...")
        try:
            # Quality filter — yangi threshold
            self.quality_filter._min_face_px = self.config.quality.min_face_px
            self.quality_filter._max_blur = self.config.quality.max_blur
            self.quality_filter._max_yaw_deg = self.config.quality.max_yaw_deg
            # Offline match threshold
            self.offline_recognizer._match_threshold = (
                self.config.offline.match_threshold
            )
            # Queue retention
            self.queue.retention_days = self.config.queue.retention_days
            self.queue.max_disk_gb = self.config.queue.max_disk_gb
            # Sampler FPS (har samper)
            for sampler in self.samplers.values():
                sampler.config = self.config.sampling
            self.logger.info("Komponentlar config yangilandi")
        except Exception as e:
            self.logger.error("Hot-reload xatosi: %s", e)

    def _queue_stats(self) -> dict[str, int]:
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
