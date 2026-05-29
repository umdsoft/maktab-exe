"""
Core moduli — barcha kamera/asinx'a uchun umumiy infrastruktura.

Modules:
    frame_bus: Shared frame ring buffer (kamera bir marta ochiladi, N viewer)
    metrics: Global metrika kolllektor
    watchdog: RAM/disk monitoring + self-healing supervisor
"""

from core.frame_bus import FrameBus, get_frame_bus
from core.metrics import MetricsRegistry, get_metrics
from core.watchdog import TaskSupervisor, Watchdog

__all__ = [
    "FrameBus", "get_frame_bus",
    "MetricsRegistry", "get_metrics",
    "Watchdog", "TaskSupervisor",
]
