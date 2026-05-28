"""
Watchdog — RAM/disk/CPU monitoring + self-healing.

Vazifalar:
    - Har 10 sek RAM/CPU/disk tekshirish
    - Yuqori RAM (>80%) — kuchli backpressure, drop rate oshirish signali
    - To'la disk (>90%) — eski navbat yozuvlarini majburiy tozalash
    - Task crash detection — supervisor orqali qayta start

Alohida thread'da ishlaydi, observability uchun ham metrika beradi.
"""

import os
import threading
import time
from typing import Callable, Optional

try:
    import psutil
    _HAS_PSUTIL = True
except ImportError:
    _HAS_PSUTIL = False

from utils.logger import get_logger
from core.metrics import get_metrics


class Watchdog:
    """
    RAM/disk monitoring + self-healing actions.
    """

    def __init__(
        self,
        ram_threshold_percent: float = 80.0,
        disk_threshold_percent: float = 90.0,
        check_interval_sec: float = 10.0,
        on_high_ram: Optional[Callable[[float], None]] = None,
        on_high_disk: Optional[Callable[[float], None]] = None,
    ):
        self.ram_threshold = ram_threshold_percent
        self.disk_threshold = disk_threshold_percent
        self.check_interval = check_interval_sec
        self.on_high_ram = on_high_ram
        self.on_high_disk = on_high_disk
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._high_ram_active = False
        self._high_disk_active = False
        self.logger = get_logger(__name__)
        # Metrics provider
        get_metrics().register_provider("watchdog", self._get_metrics)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if not _HAS_PSUTIL:
            self.logger.warning("psutil yo'q — watchdog o'chirildi")
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, name="Watchdog", daemon=True
        )
        self._thread.start()
        self.logger.info(
            f"Watchdog ishga tushdi (RAM>{self.ram_threshold}%, "
            f"disk>{self.disk_threshold}%)"
        )

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                ram = psutil.virtual_memory().percent
                disk = psutil.disk_usage(os.getcwd()).percent

                # RAM bosimi
                if ram > self.ram_threshold:
                    if not self._high_ram_active:
                        self.logger.warning(
                            f"RAM kritik: {ram:.1f}% (limit {self.ram_threshold}%)"
                        )
                        get_metrics().increment("watchdog_high_ram_events")
                        self._high_ram_active = True
                        if self.on_high_ram:
                            try:
                                self.on_high_ram(ram)
                            except Exception as e:
                                self.logger.error(f"on_high_ram callback xatosi: {e}")
                else:
                    if self._high_ram_active:
                        self.logger.info(f"RAM normal: {ram:.1f}%")
                    self._high_ram_active = False

                # Disk bosimi
                if disk > self.disk_threshold:
                    if not self._high_disk_active:
                        self.logger.warning(
                            f"Disk kritik: {disk:.1f}% (limit {self.disk_threshold}%)"
                        )
                        get_metrics().increment("watchdog_high_disk_events")
                        self._high_disk_active = True
                        if self.on_high_disk:
                            try:
                                self.on_high_disk(disk)
                            except Exception as e:
                                self.logger.error(f"on_high_disk callback xatosi: {e}")
                else:
                    self._high_disk_active = False

            except Exception as e:
                self.logger.error(f"Watchdog xatosi: {e}")

            self._stop_event.wait(timeout=self.check_interval)

    def _get_metrics(self) -> dict:
        return {
            "ram_threshold_percent": self.ram_threshold,
            "disk_threshold_percent": self.disk_threshold,
            "high_ram_active": self._high_ram_active,
            "high_disk_active": self._high_disk_active,
        }


class TaskSupervisor:
    """
    Self-healing supervisor — task crash bo'lganda qayta ishga tushiradi.

    Foydalanish:
        sup = TaskSupervisor()
        sup.supervise("camera_x", camera_capture_fn, restart_delay=5)
    """

    def __init__(self, max_restarts: int = 3, restart_window_sec: int = 60):
        self.max_restarts = max_restarts
        self.restart_window = restart_window_sec
        self._tasks: dict = {}  # name -> (thread, restart_times, restart_count)
        self._lock = threading.Lock()
        self.logger = get_logger(__name__)
        get_metrics().register_provider("supervisor", self._get_metrics)

    def supervise(
        self,
        name: str,
        target: Callable,
        args: tuple = (),
        restart_delay: float = 5.0,
    ) -> None:
        """
        Task'ni supervize qilish — crash bo'lsa qayta start.

        Args:
            name: Task nomi (log + metrika uchun)
            target: Bajariladigan funksiya (loop bo'lishi mumkin)
            args: target uchun argumentlar
            restart_delay: Restart oldidan kutish (sek)
        """
        def _wrapper():
            while True:
                try:
                    target(*args)
                    # Task normal tugadi — restart yo'q
                    self.logger.info(f"Task '{name}' normal tugadi")
                    return
                except Exception as e:
                    with self._lock:
                        info = self._tasks.setdefault(
                            name, {"restarts": [], "crashes": 0}
                        )
                        info["crashes"] += 1
                        now = time.time()
                        info["restarts"].append(now)
                        # Window dan eski entry'larni tozalash
                        info["restarts"] = [
                            t for t in info["restarts"]
                            if now - t < self.restart_window
                        ]
                        recent = len(info["restarts"])

                    self.logger.error(
                        f"Task '{name}' crash: {e} (so'nggi {self.restart_window}s "
                        f"da {recent}/{self.max_restarts} restart)"
                    )
                    get_metrics().increment(f"supervisor_crash_{name}")

                    if recent >= self.max_restarts:
                        self.logger.error(
                            f"Task '{name}' juda ko'p crash — restart to'xtatildi"
                        )
                        return
                    time.sleep(restart_delay)

        t = threading.Thread(target=_wrapper, name=f"sup_{name}", daemon=True)
        t.start()
        with self._lock:
            if name not in self._tasks:
                self._tasks[name] = {"restarts": [], "crashes": 0}
            self._tasks[name]["thread"] = t

    def _get_metrics(self) -> dict:
        with self._lock:
            return {
                name: {
                    "alive": info.get("thread").is_alive() if info.get("thread") else False,
                    "crashes": info.get("crashes", 0),
                    "recent_restarts": len(info.get("restarts", [])),
                }
                for name, info in self._tasks.items()
            }
