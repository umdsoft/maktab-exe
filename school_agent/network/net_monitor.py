"""
Internet holati kuzatuvchisi.

Bu modul quyidagi vazifalarni bajaradi:
- Markaziy serverga davriy ping (har 15 sek)
- Online/Offline holatini aniqlash
- Holat o'zgarishini boshqa modullarga xabar qilish

Holat aniqlash qoidalari:
- 3 marta ketma-ket muvaffaqiyatsiz -> OFFLINE
- 1 marta muvaffaqiyatli -> ONLINE

Tekshiruv: HEAD /health (yengil so'rov)

Example:
    monitor = NetworkMonitor(api_client)
    monitor.on_status_change(callback_function)
    monitor.start()

    # Joriy holat
    if monitor.is_online:
        send_faces_to_server()
    else:
        process_offline()

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 1.0.0
"""

import asyncio
import threading
from typing import Callable, Optional
from enum import Enum
from datetime import datetime, timezone

from network.api_client import APIClient
from utils.logger import get_logger


class NetworkStatus(Enum):
    """Tarmoq holatlari."""
    UNKNOWN = "unknown"
    ONLINE = "online"
    OFFLINE = "offline"


class NetworkMonitor:
    """
    Internet holati kuzatuvchisi.

    Markaziy serverga davriy ping yuborib internet holatini
    aniqlaydi va holat o'zgarsa boshqa modullarni xabardor qiladi.

    Attributes:
        api_client: API klienti (health check uchun)
        status: Joriy tarmoq holati
        _check_interval: Tekshiruv intervali (sek)
        _failure_threshold: Offline deb hisoblash uchun xatolar
        _consecutive_failures: Ketma-ket xatolar soni
        _status_callback: Holat o'zgarganda chaqiriladigan funksiya
        _running: Monitor ishlayotgan holat
        _thread: Monitoring thread

    Qoidalar:
        - Har 15 sekundda HEAD /health yuboriladi
        - 3 marta ketma-ket muvaffaqiyatsiz = OFFLINE
        - 1 marta muvaffaqiyatli = ONLINE

    Example:
        monitor = NetworkMonitor(api_client, check_interval=15)

        def on_change(old_status, new_status):
            print(f"Tarmoq holati: {old_status} -> {new_status}")

        monitor.on_status_change(on_change)
        monitor.start()
    """

    # Default parametrlar
    DEFAULT_CHECK_INTERVAL = 15  # sekund
    DEFAULT_FAILURE_THRESHOLD = 3

    def __init__(
        self,
        api_client: APIClient,
        check_interval: int = DEFAULT_CHECK_INTERVAL,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD
    ):
        """
        Tarmoq monitorini yaratish.

        Args:
            api_client: API klienti
            check_interval: Tekshiruv intervali (sek)
            failure_threshold: Offline uchun ketma-ket xatolar
        """
        self.api_client = api_client
        self.status = NetworkStatus.UNKNOWN
        self._check_interval = check_interval
        self._failure_threshold = failure_threshold
        self._consecutive_failures = 0
        self._consecutive_successes = 0
        self._status_callback: Optional[Callable[[NetworkStatus, NetworkStatus], None]] = None
        # threading.Event — atomar, bool race condition'siz
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_check: Optional[datetime] = None
        # Shared event loop rejimi (asosiy ish — main.py SharedLoop bilan)
        self._shared_loop: Optional[asyncio.AbstractEventLoop] = None
        self._monitor_task: Optional[asyncio.Future] = None
        self.logger = get_logger(__name__)

    def start(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        """
        Monitoringni boshlash.

        Args:
            loop: Agar berilsa — shared event loop'da task sifatida ishlaydi.
                  Agar None — eski rejim: o'z thread + event loop yaratadi
                  (backward compatibility).
        """
        if not self._stop_event.is_set() and (
            self._thread is not None or self._monitor_task is not None
        ):
            self.logger.warning("Monitor allaqachon ishlayapti")
            return

        self._stop_event.clear()

        if loop is not None:
            # Shared event loop rejimi — yagona loop, alohida thread yo'q
            self._shared_loop = loop
            self._monitor_task = asyncio.run_coroutine_threadsafe(
                self._async_monitor_loop(), loop
            )
            self.logger.info("Tarmoq monitori shared loop'da ishga tushdi")
        else:
            # Eski rejim — backward compatibility
            self._thread = threading.Thread(
                target=self._legacy_monitor_loop,
                name="NetworkMonitor",
                daemon=True
            )
            self._thread.start()
            self.logger.info("Tarmoq monitori ishga tushdi (legacy mode)")

    def stop(self) -> None:
        """Monitoringni to'xtatish."""
        if self._stop_event.is_set():
            return

        self._stop_event.set()

        # Shared loop rejimi — task'ni cancel
        if self._monitor_task is not None:
            try:
                self._monitor_task.cancel()
            except Exception as e:
                self.logger.debug(f"Monitor task cancel xatosi: {e}")
            self._monitor_task = None

        # Legacy thread rejimi
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
            self._thread = None

        self.logger.info("Tarmoq monitori to'xtatildi")

    def on_status_change(
        self,
        callback: Callable[[NetworkStatus, NetworkStatus], None]
    ) -> None:
        """
        Holat o'zgarishi callback'ini o'rnatish.

        Args:
            callback: Funksiya (eski_holat, yangi_holat) -> None
        """
        self._status_callback = callback

    def force_check(self) -> NetworkStatus:
        """
        Zudlik bilan tekshirish (normal tsikl tashqarisida).

        Shared loop bo'lsa unga submit qiladi (yagona loop).
        Bo'lmasa — yangi event loop bilan run_until_complete (legacy).

        Returns:
            NetworkStatus: Joriy holat
        """
        if self._shared_loop is not None and not self._shared_loop.is_closed():
            # Shared loop'da tekshirish
            future = asyncio.run_coroutine_threadsafe(
                self._check_connection(), self._shared_loop
            )
            try:
                success = future.result(timeout=10.0)
                self._update_status(success)
            except Exception as e:
                self.logger.error(f"force_check xatosi: {e}")
                self._update_status(False)
        else:
            # Legacy: yangi event loop
            loop = asyncio.new_event_loop()
            try:
                success = loop.run_until_complete(self._check_connection())
                self._update_status(success)
            finally:
                loop.close()

        return self.status

    async def _async_monitor_loop(self) -> None:
        """
        Async monitoring tsikli — shared event loop'da ishlaydi.

        Yagona event loop'ning bir qismi sifatida ishlaydi —
        alohida thread yo'q, yangi loop yaratilmaydi.
        """
        try:
            while not self._stop_event.is_set():
                try:
                    success = await self._check_connection()
                    self._update_status(success)
                    self._last_check = datetime.now(timezone.utc)
                except Exception as e:
                    self.logger.error(f"Tarmoq tekshiruvi xatosi: {e}")
                    self._update_status(False)

                # Stop event'ni kutish (qisqa, lekin asyncio-friendly)
                try:
                    await asyncio.wait_for(
                        asyncio.to_thread(self._stop_event.wait, self._check_interval),
                        timeout=self._check_interval + 1,
                    )
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            self.logger.debug("Monitor task bekor qilindi")
            raise

    def _legacy_monitor_loop(self) -> None:
        """
        Legacy monitoring tsikli (thread + alohida event loop).

        Faqat backward compatibility uchun. Yangi kod shared loop ishlatadi.
        """
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        try:
            while not self._stop_event.is_set():
                try:
                    success = loop.run_until_complete(self._check_connection())
                    self._update_status(success)
                    self._last_check = datetime.now(timezone.utc)
                except Exception as e:
                    self.logger.error(f"Tarmoq tekshiruvi xatosi: {e}")
                    self._update_status(False)

                # Stop event'ni kutish — busy-wait emas
                self._stop_event.wait(timeout=self._check_interval)
        finally:
            loop.close()

    async def _check_connection(self) -> bool:
        """
        Serverga ulanishni tekshirish.

        Returns:
            bool: Server javob berdi
        """
        return await self.api_client.check_health()

    def _update_status(self, success: bool) -> None:
        """
        Holat yangilash va callback chaqirish.

        Args:
            success: Tekshiruv muvaffaqiyatli
        """
        if success:
            self._consecutive_failures = 0
            self._consecutive_successes += 1

            # 1 marta muvaffaqiyatli = ONLINE
            if self.status != NetworkStatus.ONLINE:
                self._set_status(NetworkStatus.ONLINE)
        else:
            self._consecutive_successes = 0
            self._consecutive_failures += 1

            # failure_threshold marta ketma-ket xato = OFFLINE
            if self._consecutive_failures >= self._failure_threshold:
                if self.status != NetworkStatus.OFFLINE:
                    self._set_status(NetworkStatus.OFFLINE)

    def _set_status(self, new_status: NetworkStatus) -> None:
        """
        Holat o'rnatish va callback chaqirish.

        Args:
            new_status: Yangi holat
        """
        old_status = self.status
        self.status = new_status

        if old_status != new_status:
            self.logger.info(f"Tarmoq holati: {old_status.value} -> {new_status.value}")

            if self._status_callback:
                try:
                    self._status_callback(old_status, new_status)
                except Exception as e:
                    self.logger.error(f"Status callback xatosi: {e}")

    @property
    def is_online(self) -> bool:
        """Internet bormi."""
        return self.status == NetworkStatus.ONLINE

    @property
    def is_offline(self) -> bool:
        """Internet yo'qmi."""
        return self.status == NetworkStatus.OFFLINE

    @property
    def last_check_time(self) -> Optional[datetime]:
        """Oxirgi tekshiruv vaqti."""
        return self._last_check
