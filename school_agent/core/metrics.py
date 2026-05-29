"""
Metrics — global metrika kolllektor (Sessiya 5).

Barcha modullar shu yerga statistika yozadi, /metrics endpoint
shu yerdan o'qiydi. Thread-safe, hech qanday tashqi dep.

Sections:
    - agent: in-flight, submitted, completed, failed, dropped
    - cameras: per-camera FPS, total/processed/skipped
    - queue: pending, sent, acked
    - network: status, last_check, mode
    - system: RAM, CPU, disk (psutil)
    - frame_bus: per-camera subscriber count
"""

import os
import threading
import time
from collections.abc import Callable
from typing import Any

try:
    import psutil
    _HAS_PSUTIL = True
except ImportError:
    _HAS_PSUTIL = False


class MetricsRegistry:
    """Thread-safe metrika kolllektor + provider'lar registratsiyasi."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._providers: dict[str, Callable[[], dict[str, Any]]] = {}
        self._counters: dict[str, int] = {}
        self._started_at = time.time()

    def register_provider(self, name: str, fn: Callable[[], dict[str, Any]]) -> None:
        """Modul o'z metrikalarini taqdim qilish uchun callback ro'yxatga olish."""
        with self._lock:
            self._providers[name] = fn

    def increment(self, key: str, delta: int = 1) -> None:
        """Counter oshirish (oddiy sanog'i)."""
        with self._lock:
            self._counters[key] = self._counters.get(key, 0) + delta

    def get_all(self) -> dict[str, Any]:
        """Barcha metrikalarni JSON-friendly dict sifatida olish."""
        with self._lock:
            providers_snapshot = dict(self._providers)
            counters_snapshot = dict(self._counters)

        result: dict[str, Any] = {
            "uptime_seconds": round(time.time() - self._started_at, 1),
            "timestamp": time.time(),
            "counters": counters_snapshot,
        }

        for name, fn in providers_snapshot.items():
            try:
                result[name] = fn()
            except Exception as e:
                result[name] = {"error": str(e)}

        # System metrics (psutil)
        if _HAS_PSUTIL:
            try:
                proc = psutil.Process(os.getpid())
                mem = proc.memory_info()
                result["system"] = {
                    "process_rss_mb": round(mem.rss / (1024 * 1024), 1),
                    "process_cpu_percent": round(proc.cpu_percent(interval=None), 1),
                    "system_cpu_percent": round(psutil.cpu_percent(interval=None), 1),
                    "system_mem_percent": round(psutil.virtual_memory().percent, 1),
                    "disk_usage_percent": round(
                        psutil.disk_usage(os.getcwd()).percent, 1
                    ),
                }
            except Exception as e:
                result["system"] = {"error": str(e)}
        return result


# Singleton
_REGISTRY: MetricsRegistry | None = None
_REGISTRY_LOCK = threading.Lock()


def get_metrics() -> MetricsRegistry:
    global _REGISTRY
    if _REGISTRY is None:
        with _REGISTRY_LOCK:
            if _REGISTRY is None:
                _REGISTRY = MetricsRegistry()
    return _REGISTRY
