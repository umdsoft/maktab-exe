"""
Core moduli — barcha kamera/asinx'a uchun umumiy infrastruktura.

Modules:
    frame_bus: Shared frame ring buffer (kamera bir marta ochiladi, N viewer)
"""

from core.frame_bus import FrameBus, get_frame_bus

__all__ = ["FrameBus", "get_frame_bus"]
