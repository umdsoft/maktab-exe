"""
Async yordamchi funksiyalar.

Bu modul async operatsiyalarni boshqarish uchun yordamchilarni taqdim etadi:
- Event loop boshqaruvi
- Thread-safe async chaqiruvlar
- Timeout bilan operatsiyalar

Author: Xorazm viloyati Raqamlashtirish bo'limi
Version: 2.0.0
"""

import asyncio
import threading
from typing import TypeVar, Callable, Awaitable, Optional, Any
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from utils.logger import get_logger

T = TypeVar('T')

logger = get_logger(__name__)


def run_async(coro: Awaitable[T]) -> T:
    """
    Async coroutine'ni sinxron ishga tushirish.

    Mavjud event loop'ni tekshiradi va to'g'ri usulda ishga tushiradi.

    Args:
        coro: Async coroutine

    Returns:
        T: Coroutine natijasi

    Example:
        result = run_async(fetch_data())
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None and loop.is_running():
        # Event loop ishlayotgan bo'lsa, thread'da ishga tushirish
        return _run_in_thread(coro)
    else:
        # Yangi event loop yaratib ishga tushirish
        return asyncio.run(coro)


def _run_in_thread(coro: Awaitable[T]) -> T:
    """Coroutine'ni alohida thread'da ishga tushirish."""
    result = [None]
    exception = [None]
    done_event = threading.Event()

    def run():
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                result[0] = loop.run_until_complete(coro)
            finally:
                loop.close()
        except Exception as e:
            exception[0] = e
        finally:
            done_event.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    done_event.wait()

    if exception[0]:
        raise exception[0]

    return result[0]


def create_task_safe(coro: Awaitable[T]) -> Optional[asyncio.Task]:
    """
    Xavfsiz task yaratish.

    Mavjud event loop'da task yaratadi yoki None qaytaradi.

    Args:
        coro: Async coroutine

    Returns:
        Task yoki None

    Example:
        task = create_task_safe(background_job())
        if task:
            # task yaratildi
    """
    try:
        loop = asyncio.get_running_loop()
        return asyncio.create_task(coro)
    except RuntimeError:
        logger.warning("Event loop mavjud emas, task yaratilmadi")
        return None


async def run_with_timeout(
    coro: Awaitable[T],
    timeout: float,
    default: Any = None
) -> T:
    """
    Coroutine'ni timeout bilan ishga tushirish.

    Args:
        coro: Async coroutine
        timeout: Maksimal kutish vaqti (sekundlarda)
        default: Timeout'da qaytariladigan qiymat

    Returns:
        T: Natija yoki default

    Example:
        result = await run_with_timeout(slow_operation(), timeout=5.0)
    """
    try:
        return await asyncio.wait_for(coro, timeout=timeout)
    except asyncio.TimeoutError:
        logger.warning(f"Timeout ({timeout}s) oshdi")
        return default


async def gather_with_limit(
    coros: list,
    limit: int = 10,
    return_exceptions: bool = True
) -> list:
    """
    Coroutine'larni parallel ishga tushirish (limit bilan).

    Args:
        coros: Coroutine'lar ro'yxati
        limit: Bir vaqtda ishlaydigan maksimal soni
        return_exceptions: Xatoliklarni natijada qaytarish

    Returns:
        list: Natijalar ro'yxati

    Example:
        results = await gather_with_limit(
            [fetch(url) for url in urls],
            limit=5
        )
    """
    semaphore = asyncio.Semaphore(limit)

    async def limited(coro):
        async with semaphore:
            return await coro

    return await asyncio.gather(
        *[limited(coro) for coro in coros],
        return_exceptions=return_exceptions
    )


class AsyncEventBus:
    """
    Async event bus - observer pattern.

    Komponentlar orasida loose coupling uchun event-based aloqa.

    Example:
        bus = AsyncEventBus()

        # Subscribe
        async def on_data(data):
            print(f"Received: {data}")

        bus.subscribe("data_ready", on_data)

        # Publish
        await bus.publish("data_ready", {"value": 42})
    """

    def __init__(self):
        self._handlers: dict = {}
        self._lock = threading.Lock()

    def subscribe(
        self,
        event: str,
        handler: Callable[..., Awaitable[None]]
    ) -> None:
        """
        Event'ga subscribe bo'lish.

        Args:
            event: Event nomi
            handler: Async handler funksiya
        """
        with self._lock:
            if event not in self._handlers:
                self._handlers[event] = []
            self._handlers[event].append(handler)

    def unsubscribe(
        self,
        event: str,
        handler: Callable[..., Awaitable[None]]
    ) -> None:
        """
        Event'dan unsubscribe bo'lish.

        Args:
            event: Event nomi
            handler: Handler funksiya
        """
        with self._lock:
            if event in self._handlers:
                try:
                    self._handlers[event].remove(handler)
                except ValueError:
                    pass

    async def publish(self, event: str, *args, **kwargs) -> None:
        """
        Event'ni publish qilish.

        Args:
            event: Event nomi
            *args, **kwargs: Handler argumentlari
        """
        with self._lock:
            handlers = self._handlers.get(event, []).copy()

        for handler in handlers:
            try:
                await handler(*args, **kwargs)
            except Exception as e:
                logger.error(f"Event handler xatosi ({event}): {e}")

    def publish_sync(self, event: str, *args, **kwargs) -> None:
        """
        Event'ni sinxron publish qilish.

        Args:
            event: Event nomi
            *args, **kwargs: Handler argumentlari
        """
        run_async(self.publish(event, *args, **kwargs))


class PeriodicTask:
    """
    Davriy bajariladigan task.

    Example:
        async def check_health():
            # health check logic
            pass

        task = PeriodicTask(check_health, interval=30.0)
        await task.start()

        # Keyinroq
        await task.stop()
    """

    def __init__(
        self,
        coro_func: Callable[[], Awaitable[None]],
        interval: float,
        name: str = "PeriodicTask"
    ):
        """
        Davriy task yaratish.

        Args:
            coro_func: Bajariladigan async funksiya
            interval: Interval (sekundlarda)
            name: Task nomi (logging uchun)
        """
        self.coro_func = coro_func
        self.interval = interval
        self.name = name
        self._running = False
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Task'ni boshlash."""
        if self._running:
            return

        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info(f"{self.name} boshlandi (interval: {self.interval}s)")

    async def stop(self) -> None:
        """Task'ni to'xtatish."""
        if not self._running:
            return

        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

        logger.info(f"{self.name} to'xtatildi")

    async def _loop(self) -> None:
        """Asosiy tsikl."""
        while self._running:
            try:
                await self.coro_func()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"{self.name} xatosi: {e}")

            if self._running:
                await asyncio.sleep(self.interval)


# Global event bus
_event_bus: Optional[AsyncEventBus] = None


def get_event_bus() -> AsyncEventBus:
    """Global event bus olish."""
    global _event_bus
    if _event_bus is None:
        _event_bus = AsyncEventBus()
    return _event_bus
